"""A streaming backend on Magenta RealTime 2, speaking the same language as ACE.

This is the other half of the instrument. Measured on this M5 Air, idle:

    ACE (ACE Music V1 Flash)   sings real lyrics   ~27 s to render 60 s of song
    MRT2 (mrt2_small)          instrumental only   0.52 s to first audio, 1.85x real time

So the app uses both, and the split is not cosmetic. MRT2 is what makes the room
feel *live*: the camera changes and the next chunk of music is different. ACE is
what makes it *say something*: it is the only one of the two that can sing a
written line and be understood (verified by transcribing the output).

What was worth taking from space-jam:
  * the streaming shape - load once, then carry `state` from call to call, each
    call producing more audio conditioned on the same model instance;
  * `scene2music/audio.py:blend_style`, the idea that several keywords can sound
    at once as a weighted sum of embeddings renormalised to the unit sphere.
    Reproduced here as `blend()`, because a plain sum drifts off the manifold the
    model was trained on and reads as noise.

What was not worth taking: their app layer (YOLO people tracking, instrument
assignment, merge gestures). That answers "who is in the room"; this app answers
"what is the room like", and the six camera numbers already carry it.

## Two traps, both measured

1. **mlx version.** The released `.mlxfn` files were exported by mlx 0.32.1.
   With 0.32.5, `import_function` dies with `MemoryError: std::bad_alloc`. With
   0.31.2 it cannot parse the file. Pin `mlx==0.32.1`.

2. **The mlxfn path.** `MagentaRT2Mlxfn` gives 2.5x real time but, with the
   published weights, produces noise: zcr ~0.49 and correlation 0.94 against
   unconditional output, i.e. it ignores the style embedding entirely. The
   checkpoint path `MagentaRT2Mlx` gives 1.85x and real audio (zcr 0.004 for a
   slow piano prompt, correlations of ~0.00 between different prompts). Use
   `MagentaRT2Mlx`. The 0.65x speed difference is not worth a silent stream.

## Setup

    uv pip install "magenta-rt[mlx]==2.0.2" "mlx==0.32.1"
    mrt models init && mrt models download mrt2_small
"""
from __future__ import annotations

import os
import queue
import threading

import numpy as np

SR = 48000
FRAME = 25          # generate(frames=25) yields 1 s of audio; one frame is 40 ms
CHUNK = 12          # 480 ms per call: same throughput as 1 s, half the latency
MODEL = os.environ.get("MRT_MODEL", "mrt2_small")


def available() -> tuple[bool, str]:
    try:
        import mlx.core  # noqa: F401
        from magenta_rt import MagentaRT2Mlx  # noqa: F401
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"
    return True, "ok"


def blend(parts: list[tuple[float, np.ndarray]]) -> np.ndarray:
    """Weighted sum of style embeddings, renormalised to the unit sphere.

    Training-time embeddings are unit-norm, so a plain weighted sum drifts off the
    manifold and the model hears it as noise. Weight 0 is a real mute, not a vote.
    """
    acc = None
    for w, emb in parts:
        w = max(0.0, min(1.0, float(w)))
        if w <= 0:
            continue
        acc = emb * w if acc is None else acc + emb * w
    if acc is None:
        raise ValueError("nothing to blend")
    n = float(np.linalg.norm(acc))
    return acc / n if n > 1e-6 else acc


class Stream:
    """One continuous stream, owning one model for the life of the session.

    Threading, and this is not optional: MLX keeps its GPU stream in thread-local
    storage, so calling `generate` from a second thread fails with
    "There is no Stream(gpu, 1) in current thread." asyncio's `to_thread` uses a
    *pool*, so every chunk could land on a different thread. The model therefore
    gets one dedicated thread for its whole life, and callers submit work to it
    and wait for the result. (Measured: the pool version produced 0.67x real time
    and a stream of errors; this version reaches 1.85x.)
    """

    def __init__(self, model: str = MODEL):
        self.model = model
        self.mrt = None
        self.state = None
        self.style: np.ndarray | None = None
        self.style_key = ""
        self._pending: np.ndarray | None = None
        self._pending_key = ""
        self.lock = threading.Lock()
        self.chunks = 0
        self.last_error = ""
        self._jobs: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None

    # -- control, safe from any thread ------------------------------------
    def queue_style(self, emb: np.ndarray, key: str) -> None:
        with self.lock:
            self._pending = emb
            self._pending_key = key

    def _take_style(self) -> None:
        with self.lock:
            if self._pending is not None and self._pending_key != self.style_key:
                self.style = self._pending
                self.style_key = self._pending_key
                self._pending = None

    # -- the one thread that may touch mlx --------------------------------
    def _worker(self) -> None:
        from magenta_rt import MagentaRT2Mlx
        self.mrt = MagentaRT2Mlx(size=self.model)
        while True:
            job = self._jobs.get()
            if job is None:
                return
            fn, box, done = job
            try:
                box["value"] = fn()
            except Exception as e:
                box["error"] = e
            finally:
                done.set()

    def _submit(self, fn):
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._worker, daemon=True)
            self._thread.start()
        box: dict = {}
        done = threading.Event()
        self._jobs.put((fn, box, done))
        done.wait()
        if "error" in box:
            raise box["error"]
        return box.get("value")

    # -- model, always on that thread -------------------------------------
    def load(self) -> None:
        self._submit(lambda: None)  # forces the worker up and the model in

    def embed(self, text: str) -> np.ndarray:
        return self._submit(
            lambda: np.asarray(self.mrt.embed_style(text, use_mapper=True), dtype=np.float32))

    def next_chunk(self, frames: int = CHUNK) -> np.ndarray:
        """Render the next slice of audio. Returns float32 [samples, 2]."""

        def work():
            self._take_style()
            if self.style is None:
                raise RuntimeError("no style set")
            wav, self.state = self.mrt.generate(
                style=self.style, frames=frames, state=self.state)
            self.chunks += 1
            return np.asarray(wav.samples, dtype=np.float32)

        return self._submit(work)
