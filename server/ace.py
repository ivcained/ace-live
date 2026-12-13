"""ACE Music service client: start a segment, follow it, pull its PCM."""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field

import httpx

BASE = "http://127.0.0.1:23765"
SAMPLE_RATE = 48000
FRAMES_PER_SEC = 25  # the model's token grid


class AceClient:
    def __init__(self, base: str = BASE):
        self.base = base.rstrip("/")
        self._c = httpx.Client(base_url=self.base, timeout=httpx.Timeout(30.0, connect=3.0))

    # ---- service state -------------------------------------------------
    def info(self) -> dict:
        return self._c.get("/api/info").json()

    def ready(self) -> tuple[bool, str]:
        try:
            i = self.info()
        except Exception as e:  # service not running
            return False, f"service offline ({type(e).__name__})"
        r = i.get("readiness")
        if r == "ready":
            return True, "ready"
        return False, r or "unknown"

    def wake(self) -> None:
        try:
            self._c.post("/api/model/wake", json={})
        except Exception:
            pass

    # ---- songs ---------------------------------------------------------
    def start(self, **body) -> dict:
        r = self._c.post("/api/sessions", json=body)
        r.raise_for_status()
        return r.json()

    def events(self, sid: str, since: int) -> tuple[list[dict], str]:
        """Events since N. A song that has not started yet has no event log:
        the service answers 400 there, which means queued, not broken."""
        r = self._c.get(f"/api/sessions/{sid}/events", params={"since": since})
        if r.status_code in (400, 404):
            try:
                return [], self.session(sid).get("status", "queued")
            except Exception:
                return [], "queued"
        r.raise_for_status()
        d = r.json()
        return d.get("events", []), d.get("status", "")

    def session(self, sid: str) -> dict:
        r = self._c.get(f"/api/sessions/{sid}")
        r.raise_for_status()
        return r.json()

    def stop(self, sid: str) -> None:
        try:
            self._c.post(f"/api/sessions/{sid}/stop", json={})
        except Exception:
            pass

    def pcm(self, sid: str, start: int, end: int) -> bytes:
        r = self._c.get(
            f"/api/sessions/{sid}/pcm",
            params={"start": start, "end": end, "mix": "preview"},
            timeout=httpx.Timeout(60.0, connect=3.0),
        )
        r.raise_for_status()
        return r.content


@dataclass
class Segment:
    """One generated chunk of song, with its audio accumulated as it arrives."""

    sid: str
    caption: str
    bpm: int
    key: str
    seed: int
    duration: float
    lyrics: str = ""
    started: float = field(default_factory=time.time)
    status: str = "running"
    fetched_frames: int = 0
    events_seen: int = 0
    first_pcm_at: float | None = None
    done: bool = False
    error: str | None = None
    heard: list[bytes] = field(default_factory=list)  # exactly what was streamed

    def summary(self) -> dict:
        return {
            "sid": self.sid,
            "caption": self.caption,
            "lyrics": self.lyrics,
            "bpm": self.bpm,
            "key": self.key,
            "seed": self.seed,
            "duration": self.duration,
            "status": self.status,
            "audio_seconds": round(self.fetched_frames / SAMPLE_RATE, 2),
            "first_pcm_latency": (
                round(self.first_pcm_at - self.started, 2) if self.first_pcm_at else None
            ),
            "error": self.error,
        }
