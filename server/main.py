from __future__ import annotations

import asyncio
import json
import os
import time

import httpx
import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

import pads as P
import payments as pay
import record
import musical as M
from live import Engine as LiveEngine
from ace import SAMPLE_RATE, AceClient, Segment
from director import Director
from lyricist import MUSICAL_VOICE, VOICE, Lyricist

HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(os.path.dirname(HERE), "web")

# This chip renders a movement faster than it plays when nothing else is loading
# the machine: 60 s of song in 27 s at 4 steps, 37 s at 8, 60 s at 16. Those
# numbers were taken idle; under load the same run measured 0.5x, which is why an
# earlier version of this app settled for 4 steps. 8 is the better default: it
# sounds materially better and still finishes ahead of the player.
DURATION = float(os.environ.get("MOVEMENT_SECONDS", 60))
PREBUFFER = float(os.environ.get("PREBUFFER_SECONDS", 6))
STEPS = int(os.environ.get("DIT_STEPS", 8))
ABC = os.environ.get("ABC_SCORE", "0") == "1"
LEAD = float(os.environ.get("LEAD_SECONDS", 26))  # aim for the next movement this early
VOCALS = os.environ.get("VOCALS", "1") == "1"
MODE = os.environ.get("LYRIC_MODE", "song")  # song | musical

app = FastAPI()

# the miniapp runs on its own domain and posts here; only the job endpoints are
# opened up, and nothing behind them is private
app.add_middleware(
    CORSMiddleware,
    allow_origins=os.environ.get("CORS_ORIGINS", "*").split(","),
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)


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
    "engine": os.environ.get("ENGINE", "song"),  # song = ACE, live = MRT2
    "segments": [],
    "current": None,
    "render_ratio": None,
    "last_error": None,
    "total_segments": 0,
    "buffered": 0.0,
}

live = LiveEngine(director)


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
            "engine": runtime["engine"],
            "song_engine": why,
            "playing": runtime["playing"] or live.playing,
            "vocals": runtime["vocals"],
            "mode": runtime["mode"],
            "director": director.snapshot(),
            "segments": [s.summary() for s in runtime["segments"][-4:]],
            "movement_seconds": director.segment_seconds,
            "total_segments": runtime["total_segments"],
            "live": live.status(),
            "error": runtime["last_error"] or live.last_error,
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
        if not runtime["playing"] or runtime["engine"] != "song":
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
    return {"ok": True, "engine": runtime["engine"],
            "song": {"ready": ok, "why": why, "duration": DURATION, "steps": STEPS,
                     "abc": ABC, "vocals": VOCALS, "mode": runtime["mode"]},
            "live": live.status()}


@app.websocket("/ws")
async def ws(sock: WebSocket):
    await sock.accept()
    clients.add(sock)
    await sock.send_text(json.dumps({"type": "pads", "data": P.all_pads()}))
    live_task: asyncio.Task | None = None

    async def _start_live(ws_sock: WebSocket) -> None:
        """Load MRT2 if needed, then begin streaming audio on this socket."""
        nonlocal live_task
        await broadcast({"type": "engine_status", "data": {"engine": "live", "loading": True}})
        ok, why = await live.start()
        if not ok:
            await ws_sock.send_text(json.dumps(
                {"type": "engine_status", "data": {"engine": "live", "error": why}}))
            return
        live.playing = True
        live.started_at = live.started_at or time.time()
        await broadcast({"type": "engine_status", "data": live.status()})
        if live_task is None or live_task.done():
            live_task = asyncio.create_task(live.pump(ws_sock))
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
            elif t == "engine":
                want = m.get("value")
                if want in ("song", "live"):
                    runtime["engine"] = want
                    if want == "live":
                        # starting a model load takes a second; do not block the socket
                        asyncio.create_task(_start_live(sock))
                    else:
                        live.stop()
                        if runtime["current"]:
                            ace.stop(runtime["current"].sid)
                        runtime["current"] = None
                        runtime["playing"] = False
                        await broadcast({"type": "engine", "data": {"engine": "song"}})
            elif t == "play":
                if runtime["engine"] == "live":
                    await _start_live(sock)
                else:
                    runtime["playing"] = True
                    director.last_roll = 0
            elif t == "stop":
                runtime["playing"] = False
                if runtime["engine"] == "live":
                    live.stop()
                elif runtime["current"]:
                    ace.stop(runtime["current"].sid)
                director.last_roll = 0
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        live.stop()
        if live_task and not live_task.done():
            live_task.cancel()
        clients.discard(sock)


@app.get("/api/sessions")
def get_sessions():
    return {"sessions": record.recent()}


@app.post("/api/musical")
async def start_musical(req: dict):
    """One moment, one song. Returns a job; poll it for the lyric sheet and audio."""
    if pay.enabled():
        order = pay.ORDERS.get(req.get("order") or "")
        if not order:
            o = pay.new_order()
            return JSONResponse({"error": "payment required", "order": o["id"],
                                 "price_usd": o["price_usd"], "pay_to": o["pay_to"],
                                 "usdc": o["usdc"], "chain": o["chain"]}, status_code=402)
        if pay.verify(order)["status"] != "paid":
            return JSONResponse({"error": "not paid yet", "order": order["id"],
                                 "price_usd": order["price_usd"], "pay_to": order["pay_to"]},
                                status_code=402)
    job = M.new_job()
    asyncio.create_task(M.render(ace, job["id"], req, DURATION, STEPS))
    return {"id": job["id"], "status": job["status"]}


@app.get("/api/casts")
async def get_casts(fid: int, limit: int = 8):
    """Recent casts, for the words. Read-only, public data, proxied so the
    miniapp does not need its own Farcaster credentials."""
    try:
        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.get("https://api.warpcast.com/v2/casts",
                            params={"fid": fid, "limit": min(limit, 20)})
            r.raise_for_status()
            casts = r.json().get("result", {}).get("casts", [])
        return {"casts": [(c.get("text") or "")[:400] for c in casts if c.get("text")]}
    except Exception as e:
        return JSONResponse({"casts": [], "error": str(e)}, status_code=200)


@app.get("/api/musical/{jid}")
def get_musical(jid: str):
    job = M.JOBS.get(jid)
    if not job:
        return JSONResponse({"error": "no such job"}, status_code=404)
    return job


@app.get("/")
def index():
    return FileResponse(os.path.join(WEB, "index.html"))


os.makedirs(record.ROOT, exist_ok=True)
app.mount("/audio", StaticFiles(directory=record.ROOT), name="audio")
app.mount("/miniapp", StaticFiles(directory=os.path.join(os.path.dirname(HERE), "miniapp"),
                                  html=True), name="miniapp")
app.mount("/", StaticFiles(directory=WEB, html=True), name="web")


@app.on_event("startup")
async def startup():
    asyncio.create_task(status_loop())
    asyncio.create_task(segment_loop())


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("PORT", 7777)), log_level="warning")
