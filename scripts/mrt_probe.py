"""Does the room actually change the music, and how fast?

Two claims to test, neither of which can be settled by reading the docs:

  1. Throughput: MRT2 renders faster than it plays on this machine, so a live
     stream never starves. (It does: see the table printed at the end.)
  2. Responsiveness: when the style changes, the audio changes almost at once,
     because the model carries state and every new chunk is conditioned on the
     new embedding. The latency is one chunk, so the chunk size IS the number.

Note on units: `generate(frames=N)` produces N*40 ms of audio, so the natural
chunk is `frames=25` = 1 s. Smaller chunks buy latency and pay per-call overhead;
this script measures both sides of that trade.

Run: ./.venv/bin/python scripts/mrt_probe.py
"""
from __future__ import annotations

import sys
import time

import numpy as np

sys.path.insert(0, "server")
import mrt  # noqa: E402

A_TEXT = "slowcore, muted piano, deep sub, sparse, quiet room, 62 BPM"
B_TEXT = "brassy fanfare, full orchestra, bright high strings, fast, 128 BPM"


def spectrum(a: np.ndarray, sr: int = 48000) -> dict:
    mono = a.mean(axis=1) if a.ndim > 1 else a
    n = 1 << 15
    if len(mono) < n:
        mono = np.pad(mono, (0, n - len(mono)))
    spec = np.abs(np.fft.rfft(mono[:n] * np.hanning(n)))
    freqs = np.fft.rfftfreq(n, 1 / sr)
    total = spec.sum() + 1e-9
    band = lambda lo, hi: float(spec[(freqs >= lo) & (freqs < hi)].sum() / total)
    return {
        "low": round(band(20, 250), 3),
        "mid": round(band(250, 2000), 3),
        "high": round(band(2000, 12000), 3),
        "centroid": round(float((spec * freqs).sum() / total)),
        "rms": round(float(np.sqrt((mono ** 2).mean())), 4),
    }


def throughput(s, emb, chunk_frames: int, chunks: int) -> tuple[float, np.ndarray]:
    """Seconds of wall time per second of audio, for one chunk size."""
    state = None
    got = []
    t0 = time.time()
    for _ in range(chunks):
        wav, state = s.mrt.generate(style=emb, frames=chunk_frames, state=state)
        got.append(np.asarray(wav.samples, dtype=np.float32))
    wall = time.time() - t0
    audio_s = chunks * chunk_frames * 0.04
    return audio_s / wall, np.concatenate(got, axis=0)


def main() -> None:
    s = mrt.MrtStream()
    t0 = time.time()
    s._load()
    print(f"model load                     {time.time() - t0:.2f}s")

    embs = {}
    for name, text in (("A", A_TEXT), ("B", B_TEXT)):
        t = time.time()
        embs[name] = np.asarray(s.mrt.embed_style(text, use_mapper=False))
        print(f"embed {name} ({text[:28]}…)     {time.time() - t:.3f}s")

    print("\n-- throughput: how many seconds of audio per second of wall --")
    best = None
    for frames in (25, 12, 6, 3, 1):
        rt, _ = throughput(s, embs["A"], frames, max(3, 150 // frames))
        print(f"  frames={frames:2d} ({frames * 40:4d} ms/chunk)  {rt:5.2f}x real time")
        if best is None or rt > best[1]:
            best = (frames, rt)
    print(f"  fastest chunk: frames={best[0]} at {best[1]:.2f}x")

    print("\n-- responsiveness: how much of the room lands in the next chunk --")
    A_chunks, B_chunks = [], []
    state = None
    for _ in range(5):
        wav, state = s.mrt.generate(style=embs["A"], frames=25, state=state)
        A_chunks.append(np.asarray(wav.samples, dtype=np.float32))
    switch = time.time()
    for i in range(6):
        wav, state = s.mrt.generate(style=embs["B"], frames=25, state=state)
        B_chunks.append(np.asarray(wav.samples, dtype=np.float32))
        if i == 0:
            print(f"  first post-swap chunk rendered in  {time.time() - switch:.2f}s")

    a = np.concatenate(A_chunks, axis=0)
    print("  A (last chunk before swap) ", spectrum(A_chunks[-1]))
    for i, c in enumerate(B_chunks[:3]):
        print(f"  B (chunk {i + 1} after swap)   ", spectrum(c))

    n = min(len(A_chunks[-1]), len(B_chunks[0]))
    corr = float(np.corrcoef(A_chunks[-1][:n].mean(axis=1), B_chunks[0][:n].mean(axis=1))[0, 1])
    print(f"  waveform correlation across the swap: {corr:.3f}  (1 = unchanged, 0 = unrelated)")

    try:
        from magenta_rt.audio import Waveform
        Waveform(np.concatenate([a, *B_chunks], axis=0)[: 48000 * 10],
                 sample_rate=48000).write("/tmp/mrt_swap.wav")
        print("\n  wrote /tmp/mrt_swap.wav (5 s of A, then 5 s of B)")
    except Exception as e:
        print(f"\n  could not write wav: {e}")


if __name__ == "__main__":
    main()
