"""Save what the player actually heard.

Every movement is written to disk as a 16-bit WAV with the caption that made it,
so a good run survives the stop button. The audio written here is the same PCM
that was streamed to the browser, so the file and the performance are identical.
"""
from __future__ import annotations

import json
import os
import time
import wave

import numpy as np

ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "sessions")

_state = {"dir": None}


def session_dir() -> str:
    """One folder per app run, created on first save."""
    if _state["dir"] is None:
        stamp = time.strftime("%Y-%m-%d-%H%M")
        path = os.path.join(ROOT, stamp)
        os.makedirs(path, exist_ok=True)
        _state["dir"] = path
    return _state["dir"]


def _slug(text: str, limit: int = 32) -> str:
    keep = "".join(c if c.isalnum() or c in " -_" else " " for c in text).split()
    return "-".join(keep)[:limit].lower().strip("-") or "movement"


def save_movement(index: int, seg_summary: dict, pcm: bytes, state: dict) -> dict:
    """Write one movement. Returns what was written, for the browser to link."""
    if not pcm:
        return {"saved": False, "reason": "no audio"}

    folder = session_dir()
    name = f"{index:02d}-{_slug(seg_summary['caption'])}-{seg_summary['bpm']}bpm.wav"
    path = os.path.join(folder, name)

    samples = np.frombuffer(pcm, dtype="<f4")
    frames = samples.reshape(-1, 2) if samples.size % 2 == 0 else samples.reshape(-1, 1)
    # 16-bit is what every player and DAW opens without asking questions
    pcm16 = np.clip(frames, -1.0, 1.0)
    pcm16 = (pcm16 * 32767.0).astype("<i2")

    with wave.open(path, "wb") as w:
        w.setnchannels(pcm16.shape[1])
        w.setsampwidth(2)
        w.setframerate(48000)
        w.writeframes(pcm16.tobytes())

    entry = {
        "file": name,
        "index": index,
        "seconds": round(samples.size / 2 / 48000, 2),
        "caption": seg_summary["caption"],
        "lyrics": seg_summary.get("lyrics", ""),
        "bpm": seg_summary["bpm"],
        "key": seg_summary["key"],
        "seed": seg_summary["seed"],
        "at": time.strftime("%H:%M:%S"),
        "pads": state.get("pads", []),
        "colours": state.get("colours", []),
        "text": state.get("text", ""),
    }
    _append_manifest(folder, entry)
    return {"saved": True, "file": name, "folder": os.path.basename(folder)}


def _append_manifest(folder: str, entry: dict) -> None:
    path = os.path.join(folder, "session.json")
    try:
        with open(path) as f:
            data = json.load(f)
    except Exception:
        data = {"started": time.strftime("%Y-%m-%d %H:%M"), "movements": []}
    data["movements"].append(entry)
    with open(path, "w") as f:
        json.dump(data, f, indent=2)


def recent(limit: int = 20) -> list[dict]:
    """Flatten the newest session folders into a list for the browser."""
    if not os.path.isdir(ROOT):
        return []
    out = []
    for folder in sorted(os.listdir(ROOT), reverse=True)[:3]:
        path = os.path.join(ROOT, folder, "session.json")
        try:
            with open(path) as f:
                data = json.load(f)
        except Exception:
            continue
        for m in data.get("movements", []):
            out.append({**m, "url": f"/audio/{folder}/{m['file']}"})
    return out[:limit]
