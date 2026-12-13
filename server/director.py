"""Director: camera signals + clicked pads -> one musical state -> one caption.

The model never sees video. It sees a caption and a few overrides. This module is
the whole translation layer, and it is deliberately rate-limited: musical state
moves in steps, once per segment, because a key change every two seconds is noise.
"""
from __future__ import annotations

import math
import time

import pads as P

MAJOR_NOTES = ["C major", "F major", "B\u266d major", "E\u266d major", "G major", "D major", "A major"]
MINOR_NOTES = ["A minor", "D minor", "G minor", "C minor", "F minor", "F\u266f minor", "B minor"]

ENERGY_WORDS = [
    (0.22, "barely there, notes left to ring"),
    (0.42, "restrained, unhurried"),
    (0.62, "steady and confident"),
    (0.82, "driving and loud"),
    (1.01, "frantic, maximal, everything at once"),
]


def _ema(prev, new, alpha):
    return new if prev is None else prev + (new - prev) * alpha


class Director:
    def __init__(self, segment_seconds: float = 16.0, movement_seconds: float = 75.0):
        self.segment_seconds = segment_seconds
        self.movement_seconds = movement_seconds

        # smoothed camera features
        self.f = {
            "valence": 0.0,
            "arousal": 0.35,
            "motion": 0.15,
            "warmth": 0.5,
            "brightness": 0.5,
            "presence": 0.0,
        }
        self.face = False
        self.last_feature_at = 0.0

        # clicked intent
        self.pads: dict[str, set[str]] = {"emotion": set(), "color": set(), "symbol": set(), "feeling": set()}
        self.text = ""
        self.lock = False  # pads dominate the camera

        # musical state
        self.bpm = 92
        self.key = "B\u266d major"
        self.meter = 4
        self.seed = 7

        self.movement_started = time.time()
        self.last_roll = 0.0
        self._rolled_state = None

    # ---------------------------------------------------------------- input
    def feed(self, feat: dict) -> None:
        """A control vector from the browser, ~8 Hz."""
        now = time.time()
        self.last_feature_at = now
        self.face = bool(feat.get("face"))
        w = 0.25 if self.face else 0.06  # hold what we have when the face is gone
        for k in ("valence", "arousal", "motion", "warmth", "brightness"):
            if k in feat:
                self.f[k] = _ema(self.f[k], float(feat[k]), w)
        self.f["presence"] = _ema(self.f["presence"], 1.0 if self.face else 0.0, 0.2)

    def toggle(self, group: str, pad_id: str) -> None:
        g = next((x for x in P.PAD_GROUPS if x["id"] == group), None)
        if not g:
            return
        if g["single"]:
            self.pads[group] = set() if pad_id in self.pads[group] else {pad_id}
        else:
            s = self.pads[group]
            s.discard(pad_id) if pad_id in s else s.add(pad_id)

    def clear_pads(self) -> None:
        for k in self.pads:
            self.pads[k] = set()

    # --------------------------------------------------------------- state
    def _genres(self) -> str:
        a, v = self.f["arousal"], self.f["valence"]
        energy = "calm" if a < 0.3 else "mid" if a < 0.55 else "high" if a < 0.8 else "peak"
        ton = "bright" if self.f["valence"] >= 0 else "dark"
        return P.GENRES[f"{energy}_{ton}"]

    def target_bpm(self) -> int:
        """Camera sets a tempo; clicked emotions pull it toward their own."""
        bpm = 58 + self.f["arousal"] * 74 + self.f["motion"] * 22
        pulls = []
        for pid in self.pads["emotion"]:
            p = P.lookup("emotion", pid)
            if p and "bpm" in p:
                pulls.append(p["bpm"])
        if pulls:
            bpm = (bpm + sum(pulls) / len(pulls)) / 2
        return int(max(58, min(150, round(bpm / 2) * 2)))

    def target_key(self) -> str:
        """Clicking a colour is the strongest key intent there is."""
        colors = [P.lookup("color", c) for c in self.pads["color"]]
        colors = [c for c in colors if c]
        if colors:
            return colors[0]["key"]
        warm = self.f["warmth"]
        table = MAJOR_NOTES if self.f["valence"] >= -0.1 else MINOR_NOTES
        idx = int(round(warm * (len(table) - 1)))
        return table[idx]

    def energy_word(self) -> str:
        a = self.f["arousal"]
        for limit, word in ENERGY_WORDS:
            if a < limit:
                return word
        return ENERGY_WORDS[-1][1]

    def texture(self) -> str:
        b, w = self.f["brightness"], self.f["warmth"]
        tone = "bright, crystalline highs, open top end" if b > 0.62 else "dark, muffled, low-passed" if b < 0.38 else "balanced, natural tone"
        heat = "warm, analog, saturated" if w > 0.6 else "cold, digital, clean" if w < 0.4 else "neutral, dry"
        return f"{heat}, {tone}"

    # ------------------------------------------------------------- caption
    def caption(self, extra: str = "") -> str:
        bits: list[str] = []
        for pid in sorted(self.pads["emotion"]):
            p = P.lookup("emotion", pid)
            if p:
                bits.append(p["block"])
        bits.append(self._genres())
        for pid in sorted(self.pads["color"]):
            p = P.lookup("color", pid)
            if p:
                bits.append(p["block"])
        for pid in sorted(self.pads["symbol"]):
            p = P.lookup("symbol", pid)
            if p:
                bits.append(p["block"])
        for pid in sorted(self.pads["feeling"]):
            p = P.lookup("feeling", pid)
            if p:
                bits.append(p["block"])
        bits.append(f"{self.bpm} BPM, {self.meter}/4")
        bits.append(self.energy_word())
        if not self.lock:
            bits.append(self.texture())
            if self.f["motion"] > 0.5:
                bits.append("percussion follows movement, busy")
        if self.text.strip():
            bits.append(self.text.strip())
        if extra:
            bits.append(extra)

        seen, out = set(), []
        for b in bits:
            k = b.lower()
            if k not in seen:
                seen.add(k)
                out.append(b)
        s = ", ".join(out)
        return s[:700]

    # ------------------------------------------------------------- rolling
    def _distance(self) -> float:
        """How far the camera state has moved since the last segment started."""
        if not self._rolled_state:
            return 1.0
        keys = ("arousal", "valence", "brightness", "motion")
        d = math.sqrt(sum((self.f[k] - self._rolled_state[k]) ** 2 for k in keys) / len(keys))
        if self._rolled_pads != self._pad_signature():
            d += 0.35
        return d

    def _pad_signature(self):
        return tuple(sorted((g, tuple(sorted(s))) for g, s in self.pads.items()))

    def due(self, now: float | None = None) -> bool:
        now = now or time.time()
        if not self.last_roll:
            return True
        age = now - self.last_roll
        if age >= self.segment_seconds:
            return True
        if age >= 5.5 and self._distance() > 0.34:
            return True
        return False

    def roll(self) -> dict:
        """Commit one segment's musical state. Called when a segment starts."""
        now = time.time()
        # key moves freely if a colour was clicked, otherwise once per movement
        tkey = self.target_key()
        if tkey != self.key:
            if self.pads["color"] or now - self.movement_started > self.movement_seconds:
                self.key = tkey
                if not self.pads["color"]:
                    self.movement_started = now
        # tempo glides, it never jumps
        tb = self.target_bpm()
        self.bpm = int(max(56, min(152, self.bpm + max(-8, min(8, tb - self.bpm)))))
        self.seed = (self.seed + 1) % 100000
        self._rolled_state = dict(self.f)
        self._rolled_pads = self._pad_signature()
        self.last_roll = now
        return {"bpm": self.bpm, "key": self.key, "meter": self.meter, "seed": self.seed}

    def snapshot(self) -> dict:
        return {
            "features": {k: round(v, 3) for k, v in self.f.items()},
            "face": self.face,
            "bpm": self.bpm,
            "key": self.key,
            "meter": self.meter,
            "mode": "locked" if self.lock else "camera + pads",
            "pads": {k: sorted(v) for k, v in self.pads.items()},
            "text": self.text,
            "caption": self.caption(),
            "distance": round(self._distance(), 3),
        }
