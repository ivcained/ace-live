from __future__ import annotations

import asyncio
import json
import os
import time

import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

import pads as P
import record
from ace import SAMPLE_RATE, AceClient, Segment
from director import Director
from lyricist import MUSICAL_VOICE, VOICE, Lyricist

HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(os.path.dirname(HERE), "web")

# This chip renders audio at roughly 1x realtime and needs ~20 s before the first
# window exists, so the unit is a movement, not a beat. These are the knobs that
# were measured on an M5 Air: abc off and 4 diffusion steps are what make it keep up.
DURATION = float(os.environ.get("MOVEMENT_SECONDS", 60))
PREBUFFER = float(os.environ.get("PREBUFFER_SECONDS", 6))
STEPS = int(os.environ.get("DIT_STEPS", 4))
ABC = os.environ.get("ABC_SCORE", "0") == "1"
LEAD = float(os.environ.get("LEAD_SECONDS", 26))  # aim for the next movement this early
VOCALS = os.environ.get("VOCALS", "1") == "1"
MODE = os.environ.get("LYRIC_MODE", "song")  # song | musical

app = FastAPI()


@app.middleware("http")
async def no_store(request, call_next):
    """The page, its script and its stylesheet are edited in place while live:
    never let the browser serve a stale copy."""
    resp = await call_next(request)
    if request.url.path.endswith((".js", ".css", ".html")) or request.url.path == "/":
        resp.headers["Cache-Control"] = "no-store, must-revalidate"
    return resp
ace = AceClient()

director = Director(segment_seconds=DURATION)
lyricist = Lyricist()
clients: set[WebSocket] = set()

runtime = {
    "playing": False,
    "vocals": VOCALS,
    "mode": MODE,
    "segments": [],
    "current": None,
    "render_ratio": None,
    "last_error": None,
    "total_segments": 0,
    "buffered": 0.0,
}


async def broadcast(msg: dict) -> None:
    data = json.dumps(msg)
    for ws in list(clients):
        try:
            await ws.send_text(data)
        except Exception:
            clients.discard(ws)


async def broadcast_pcm(data: bytes) -> None:
    for ws in list(clients):
        try:
            await ws.send_bytes(data)
        except Exception:
            clients.discard(ws)


async def status_loop() -> None:
    while True:
        await asyncio.sleep(0.5)
        ok, why = await asyncio.to_thread(ace.ready)
        if not ok and runtime["playing"]:
            ace.wake()
        await broadcast({
            "type": "state",
            "engine": why,
            "playing": runtime["playing"],
            "vocals": runtime["vocals"],
            "mode": runtime["mode"],
            "director": director.snapshot(),
            "segments": [s.summary() for s in runtime["segments"][-4:]],
            "movement_seconds": director.segment_seconds,
            "total_segments": runtime["total_segments"],
            "error": runtime["last_error"],
        })


async def pump(seg: Segment) -> None:
    """Hold the first PREBUFFER seconds, then stream the rest as the engine writes it."""
    t0 = time.time()
    announced = False
    while True:
        try:
            events, status = await asyncio.to_thread(ace.events, seg.sid, seg.events_seen)
        except Exception as e:
            seg.error = f"events: {e}"
            break
        seg.status = status or seg.status

        newest_end = 0
        for ev in events:
            seg.events_seen = max(seg.events_seen, ev.get("seq", 0))
            if ev.get("event") == "audio":
                newest_end = max(newest_end, int(ev["end"]))
            elif ev.get("event") == "error":
                seg.error = ev.get("message", "error")

        head = int(PREBUFFER * SAMPLE_RATE)
        if newest_end > seg.fetched_frames and (announced or newest_end >= head or status != "running"):
            announced = True
            start = seg.fetched_frames
            while start < newest_end:
                end = min(newest_end, start + SAMPLE_RATE * 4)
                try:
                    chunk = await asyncio.to_thread(ace.pcm, seg.sid, start, end)
                except Exception as e:
                    seg.error = f"pcm: {e}"
                    break
                if not chunk:
                    break
                await broadcast({"type": "pcm", "sid": seg.sid, "bytes": len(chunk)})
                await broadcast_pcm(chunk)
                seg.heard.append(chunk)
                start = end
                seg.fetched_frames = start
                if seg.first_pcm_at is None:
                    seg.first_pcm_at = time.time()
                    await broadcast({"type": "movement_start", "segment": seg.summary()})

        if status in ("complete", "stopped", "failed"):
            seg.done = True
            break
        if seg.error:
            break
        await asyncio.sleep(0.1)

    seg.done = True
    walls = time.time() - seg.started
    audio_s = seg.fetched_frames / SAMPLE_RATE
    runtime["render_ratio"] = round(audio_s / walls, 3) if walls > 0 else None
    runtime["total_segments"] += 1

    summary = seg.summary()
    saved = {}
    try:
        index = runtime["total_segments"]
        saved = await asyncio.to_thread(
            record.save_movement, index, summary, b"".join(seg.heard), director.snapshot()
        )
    except Exception as e:
        saved = {"saved": False, "reason": str(e)}
    seg.heard.clear()

    await broadcast({
        "type": "movement_end",
        "segment": {**summary, "saved": saved},
        "render_ratio": runtime["render_ratio"],
    })


async def segment_loop() -> None:
    while True:
        if not runtime["playing"]:
            await asyncio.sleep(0.25)
            continue

        # start the next movement so its first window (about 22 s on this chip) lands
        # before the current one runs out in the player
        cur = runtime["current"]
        if cur is not None and not cur.done:
            playing_for = time.time() - (cur.first_pcm_at or time.time())
            if playing_for < cur.duration - LEAD:
                await asyncio.sleep(0.3)
                continue

        if not director.due():
            await asyncio.sleep(0.2)
            continue

        ok, why = await asyncio.to_thread(ace.ready)
        if not ok:
            runtime["last_error"] = f"engine {why}"
            await asyncio.sleep(1.0)
            continue

        state = director.roll()
        snap = director.snapshot()
        # a song with words needs the caption to ask for a singer, or the engine
        # writes the same arrangement as an instrumental
        musical = runtime["mode"] == "musical"
        voice = (MUSICAL_VOICE + ", " + VOICE) if musical else VOICE
        caption = director.caption(extra=voice if runtime["vocals"] else "instrumental, no vocals")
        lyrics = (lyricist.write(snap, snap["features"], caption, mode=runtime["mode"])
                  if runtime["vocals"] else "")
        body = {
            "caption": caption,
            "lyrics": lyrics,
            "duration": director.segment_seconds,
            "bpm": state["bpm"],
            "keyscale": state["key"],
            "timesignature": state["meter"],
            "seed": state["seed"],
            "streaming": True,
            "music": True,
            "abc": ABC,
            "steps": STEPS,
        }
        try:
            j = await asyncio.to_thread(ace.start, **body)
        except Exception as e:
            runtime["last_error"] = f"start: {e}"
            await asyncio.sleep(1.0)
            continue

        seg = Segment(sid=j["id"], caption=caption, bpm=state["bpm"], key=state["key"],
                      seed=state["seed"], duration=director.segment_seconds, lyrics=lyrics)
        runtime["current"] = seg
        runtime["segments"].append(seg)
        runtime["segments"] = runtime["segments"][-8:]
        runtime["last_error"] = None
        await broadcast({
            "type": "movement_queued",
            "segment": seg.summary(),
            "caption": caption,
            "lyrics": lyrics,
            "bpm": state["bpm"],
            "key": state["key"],
        })
        asyncio.create_task(pump(seg))


@app.get("/api/pads")
def get_pads():
    return P.all_pads()


@app.get("/api/health")
def health():
    ok, why = ace.ready()
    return {"engine": why, "ok": ok, "playing": runtime["playing"], "duration": DURATION,
            "steps": STEPS, "abc": ABC, "vocals": VOCALS}


@app.websocket("/ws")
async def ws(sock: WebSocket):
    await sock.accept()
    clients.add(sock)
    await sock.send_text(json.dumps({"type": "pads", "data": P.all_pads()}))
    try:
        while True:
            m = json.loads(await sock.receive_text())
            t = m.get("type")
            if t == "features":
                director.feed(m.get("data") or {})
            elif t == "pad":
                director.toggle(m["group"], m["id"])
            elif t == "clear":
                director.clear_pads()
            elif t == "text":
                director.text = m.get("value", "")
            elif t == "lock":
                director.lock = bool(m.get("value"))
            elif t == "vocals":
                runtime["vocals"] = bool(m.get("value"))
            elif t == "mode":
                runtime["mode"] = m.get("value") if m.get("value") in ("song", "musical") else "song"
            elif t == "play":
                runtime["playing"] = True
                director.last_roll = 0
            elif t == "stop":
                runtime["playing"] = False
                if runtime["current"]:
                    ace.stop(runtime["current"].sid)
                director.last_roll = 0
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        clients.discard(sock)


@app.get("/api/sessions")
def get_sessions():
    return {"sessions": record.recent()}


@app.get("/")
def index():
    return FileResponse(os.path.join(WEB, "index.html"))


os.makedirs(record.ROOT, exist_ok=True)
app.mount("/audio", StaticFiles(directory=record.ROOT), name="audio")
app.mount("/", StaticFiles(directory=WEB, html=True), name="web")


@app.on_event("startup")
async def startup():
    asyncio.create_task(status_loop())
    asyncio.create_task(segment_loop())


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("PORT", 7777)), log_level="warning")
