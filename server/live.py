"""The live engine: MRT2 streaming, driven by the same director as the songs.

`Engine` exists so the browser does not have to care which model is behind the
sound. Two paths reach the ear, and they are not interchangeable:

    engine=live   MRT2, instrumental, 0.5 s to first sound, keeps up with playback
    engine=song   ACE, can sing a written line, but a movement takes ~40 s to render

The live path is what makes it an instrument. The song path is what makes it say
something. The transport offers both, and the switch is honest about the trade.
"""
from __future__ import annotations

import asyncio
import time

import numpy as np
from fastapi import WebSocket

import director as D
import mrt


class Engine:
    def __init__(self, director: D.Director):
        self.director = director
        self.stream: mrt.Stream | None = None
        self.playing = False
        self.started_at = 0.0
        self.chunks = 0
        self.last_error = ""
        self.style_text = ""
        self._embed_lock = asyncio.Lock()

    # ------------------------------------------------------------ lifecycle
    async def start(self) -> tuple[bool, str]:
        if self.stream is not None:
            return True, "already running"
        ok, why = mrt.available()
        if not ok:
            return False, why
        try:
            self.stream = mrt.Stream()
            await asyncio.to_thread(self.stream.load)
        except Exception as e:
            self.stream = None
            return False, f"{type(e).__name__}: {e}"
        await self._push_style()
        return True, "ok"

    def stop(self) -> None:
        self.playing = False
        self.stream = None
        self.started_at = 0.0

    # ------------------------------------------------------------ the room
    async def _push_style(self) -> None:
        """Turn the director's caption into an embedding and hand it to the model."""
        if not self.stream:
            return
        snap = self.director.snapshot()
        caption = snap.get("caption") or ""
        if not caption:
            return
        key = f"{caption}|{snap.get('bpm')}|{snap.get('key')}"
        if key == self.stream.style_key or key == self.stream._pending_key:
            return
        async with self._embed_lock:
            try:
                emb = await asyncio.to_thread(self.stream.embed, caption)
            except Exception as e:
                self.last_error = f"embed: {e}"
                return
        self.stream.queue_style(emb, key)
        self.style_text = caption

    # ------------------------------------------------------------ the audio
    async def pump(self, sock: WebSocket) -> None:
        """Send audio chunks to one socket for as long as it is playing.

        The model renders a 480 ms chunk in ~260 ms, so the pump sleeps the
        difference. Sending as fast as possible would just fill the browser's
        buffer with audio it will not reach for another second.
        """
        if not self.stream:
            return
        while self.playing and self.stream:
            chunk_seconds = mrt.CHUNK * 0.04
            t0 = time.time()
            try:
                await self._push_style()
                samples = await asyncio.to_thread(self.stream.next_chunk)
            except Exception as e:
                self.last_error = f"chunk: {e}"
                await asyncio.sleep(0.2)
                continue
            pcm = samples.astype("<f4").tobytes()
            try:
                await sock.send_bytes(pcm)
            except Exception:
                break
            self.chunks += 1
            spent = time.time() - t0
            # keep a small lead so the browser never runs dry
            await asyncio.sleep(max(0.0, chunk_seconds * 0.55 - spent))

    # ------------------------------------------------------------ reporting
    def status(self) -> dict:
        return {
            "ready": self.stream is not None,
            "playing": self.playing,
            "chunks": self.chunks,
            "style": self.stream.style_key[:80] if self.stream else "",
            "style_text": self.style_text,
            "elapsed": round(time.time() - self.started_at, 1) if self.started_at else 0,
            "error": self.last_error,
        }
