"""Musical: one person, one moment, one song — the job the miniapp asks for.

The live app steers continuously. This is the transactional version: send what the
camera saw, the person's name and their recent casts, get back a lyric sheet and a
rendered song. A render takes a minute or two on this hardware, so the work is a
job you poll rather than a request you wait on.
"""
from __future__ import annotations

import os
import sys
import time
import uuid

import httpx

import lyricist as L
import record
from director import Director

JOBS: dict[str, dict] = {}
KEEP = 40  # forget old jobs; the audio is already on disk


def new_job() -> dict:
    if len(JOBS) > KEEP:
        for k in sorted(JOBS, key=lambda k: JOBS[k]["created"])[: len(JOBS) - KEEP]:
            JOBS.pop(k, None)
    jid = uuid.uuid4().hex[:12]
    JOBS[jid] = {"id": jid, "status": "queued", "created": time.time(),
                 "libretto": "", "caption": "", "audio": None, "error": None}
    return JOBS[jid]


def _history_text(history: list[str], limit: int = 8) -> str:
    """Recent casts, trimmed: enough to know what the person talks about."""
    lines = [h.strip().replace("\n", " ")[:220] for h in history[:limit] if h and h.strip()]
    return "\n".join("- " + l for l in lines)


async def render(ace, jid: str, req: dict, duration: float, steps: int) -> None:
    """Write the scene, render it, publish the audio. Runs as its own task."""
    job = JOBS[jid]
    try:
        job["status"] = "writing"
        feats = {k: float(req.get("features", {}).get(k, 0.5)) for k in
                 ("valence", "arousal", "motion", "warmth", "brightness", "presence")}
        d = Director(segment_seconds=duration)
        d.feed({**feats, "face": bool(req.get("face", feats.get("presence", 0) > 0.5))})
        d.text = ""  # features only: the typed line belongs to the live app
        state = d.roll()
        snap = d.snapshot()

        name = (req.get("name") or "").strip()[:24]
        history = _history_text(req.get("history") or [])
        caption = d.caption(extra=f"{L.MUSICAL_VOICE}, {L.VOICE}")
        words = L.Lyricist()
        # the history is context for the words, never for the music
        lyrics = words.write({**snap, "history": history}, snap["features"], caption,
                             mode="musical", name=name) if history else \
            words.write(snap, snap["features"], caption, mode="musical", name=name)
        job["libretto"] = lyrics
        job["caption"] = caption

        job["status"] = "rendering"
        j = await _to_thread(ace.start, caption=caption, lyrics=lyrics, duration=duration,
                            bpm=state["bpm"], keyscale=state["key"], timesignature=4,
                            seed=state["seed"], streaming=False, music=True,
                            abc=False, steps=steps)
        sid = j["id"]
        deadline = time.time() + max(600, duration * 8)
        while time.time() < deadline:
            s = await _to_thread(ace.session, sid)
            if s.get("status") in ("complete", "failed"):
                break
            if s.get("status") == "failed":
                raise RuntimeError("render failed")
            await _sleep(3)

        folder = record.session_dir()
        fname = f"{uuid.uuid4().hex[:8]}-{_slug(name or 'musical')}.flac"
        path = os.path.join(folder, fname)
        await _to_thread(_download, f"http://127.0.0.1:23765/api/sessions/{sid}/flac", path)
        job["audio"] = f"/audio/{os.path.basename(folder)}/{fname}"
        job["status"] = "done"
    except Exception as e:  # the caller sees the reason, the server stays up
        job["status"] = "failed"
        job["error"] = f"{type(e).__name__}: {e}"


def _slug(text: str) -> str:
    keep = "".join(c if c.isalnum() else "-" for c in text.lower())
    return "-".join(p for p in keep.split("-") if p)[:24] or "musical"


def _download(url: str, path: str) -> None:
    with httpx.stream("GET", url, timeout=120) as r:
        r.raise_for_status()
        with open(path, "wb") as f:
            for chunk in r.iter_bytes(65536):
                f.write(chunk)


async def _to_thread(fn, *a, **kw):
    import asyncio
    return await asyncio.to_thread(fn, *a, **kw)


async def _sleep(seconds: float) -> None:
    import asyncio
    await asyncio.sleep(seconds)
