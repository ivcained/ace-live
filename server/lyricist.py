"""Lyricist: what the camera sees, and what you clicked, written as a song.

The engine takes `lyrics` with section tags, so a movement can have a singer. This
module turns the director's state into a verse and a chorus. It is local and
deterministic: the same room on the same movement gives the same words, and no
text ever leaves the machine unless you point LYRICS_URL at an endpoint.

The words are built from what is actually measured: how dark the room is, whether
the light is warm or cold, whether you are still, whether a face is in frame. A
typed line, if you type one, becomes the hook.
"""
from __future__ import annotations

import json
import os
import random
import urllib.request

# Lines are concrete on purpose. An abstraction ("a feeling of loss") gives the
# model nothing to sing; a streetlight through a blind gives it somewhere to go.
BANK = {
    "dark": [
        "Streetlight through the blinds, cutting the room in two",
        "The radiator ticks like it is counting something",
        "Somewhere a door closes and nobody says goodnight",
        "I know this ceiling better than I know the day",
        "Coffee gone cold beside the bed",
        "The lamp is off and I am still awake",
        "Every window on the street has gone to sleep",
        "Nothing in this house will tell me the time",
    ],
    "bright": [
        "Morning comes in sideways through the kitchen glass",
        "Dust turning slowly in the light",
        "The whole street is awake before I am",
        "Sun on the floorboards, warm as a hand",
        "White walls and nowhere to hide",
        "The kettle starts and the day agrees to begin",
        "Linen, lemon light, an open door",
        "Everything is louder in the afternoon",
    ],
    "warm": [
        "Your coat still hanging where you left it",
        "Amber on the table, honey in the glass",
        "The room holds its heat like it knows you are coming",
        "Bread and salt and a slow evening",
        "We keep the good plates for no one in particular",
        "Candle wax on the wood, a ring of old light",
        "You hum something I almost recognise",
        "The sofa has your shape and I sit in it",
    ],
    "cold": [
        "Blue hour, and the glass is honest",
        "Frost on the window like a signature",
        "Static on the radio, a room without heat",
        "I left the door open and the city came in",
        "Everything here is chrome and distant",
        "My breath is the only thing moving in this room",
        "Neon on the wet street, no one walking",
        "The phone lights up and it is nobody",
    ],
    "still": [
        "I have not moved in an hour and it suits me",
        "The clock is the loudest thing in the house",
        "Let the afternoon go by without me",
        "I am learning how to do nothing well",
        "The dust settles and I let it",
        "Time moves and I do not",
    ],
    "moving": [
        "I have been walking since the light changed",
        "Every corner wants to be the next one",
        "My hands do not know where to put themselves",
        "The floor is keeping count of my steps",
        "Something in me will not sit down",
        "I keep the engine running in the drive",
    ],
    "alone": [
        "Nobody calls and I have stopped expecting it",
        "One plate, one glass, one chair pulled out",
        "I talk to the room and the room is polite",
        "The evening is mine and it is a lot of it",
    ],
    "together": [
        "Two cups on the table and neither is mine",
        "You are across the room and that is close enough",
        "We do not speak and it is not silence",
        "The lamp between us does the talking",
    ],
}

HOOKS = [
    "Stay in the {s} a little longer",
    "Hold the {s} till the morning",
    "{S}, and the night keeps going",
    "I could live in this {s}",
    "Keep me where the {s} is",
    "Everything is {s} now",
    "Nothing here but {s}",
    "Say it again, say the {s}",
]

CLOSERS = [
    "and I let it happen",
    "and I do not fight it",
    "and the hour goes soft",
    "and nothing needs a name",
    "and it holds",
    "and I stay",
]

VOICE = "intimate close-mic lead vocal, breathy, sung in english, clear diction"

# Musical mode: the verse describes the room as it is right now, in present tense,
# the way a character sings about the moment they are standing in. Third person,
# short lines, no abstractions: the camera is the stage direction.
STAGE = {
    "dark": [
        "The lights are down and nobody is leaving",
        "She is standing where the hallway ends",
        "The whole room is holding its breath",
        "Somebody's jacket on the floor, nobody claims it",
        "The clock above the door has stopped being useful",
        "Everyone is waiting for the one who is late",
    ],
    "bright": [
        "Sun through the high windows, dust in the air",
        "Everybody talking and nobody listening",
        "The bell has gone and no one has moved",
        "He walks in and the light changes",
        "Four walls, a floor, and a reason to be here",
        "The afternoon is loud and nobody minds",
    ],
    "warm": [
        "Somebody laughs and the whole room warms up",
        "Her hands are shaking and she does not hide it",
        "There is a coat on the chair that means someone stayed",
        "Two of them talking like the hallway is empty",
        "The room leans in, and the room is not subtle",
    ],
    "cold": [
        "Everything here is chrome and fluorescent",
        "Nobody touches, everybody looks",
        "The corridor is honest and the corridor is cold",
        "A phone lights up in a pocket and dies",
        "The air is doing all the talking",
    ],
    "still": [
        "Nobody moves and the moment gets bigger",
        "Hold it, hold it, nobody breathe",
        "The scene is standing perfectly still",
        "This is the second before everything",
    ],
    "moving": [
        "They are moving now, all of them at once",
        "Feet on the floor, the floor is keeping time",
        "Somebody turns and the whole scene turns",
        "It starts in the shoulders and it does not stop",
    ],
    "alone": [
        "One person in a room built for thirty",
        "He is the only one here and he is enough",
        "The empty seats are part of the scene",
    ],
    "together": [
        "Two of them, and the rest of the room is spare",
        "They are close enough to be a chorus",
        "She looks up and he is already looking",
    ],
}

BEATS = [
    "This is the part where it happens",
    "Right here, right now, this is the song",
    "Say it out loud, say it in front of everyone",
    "Nobody planned this and everybody is in it",
    "Hold the note, hold the whole room with it",
    "And the scene goes on, and the scene is the song",
]

MUSICAL_VOICE = (
    "musical theatre cast album, sung dialogue through-composed, "
    "piano and strings, small orchestra, stage reverb"
)


def palette(f: dict) -> dict[str, str]:
    """Turn six numbers into the two or three words the words are drawn from."""
    dark = f.get("brightness", 0.5) < 0.45
    warm = f.get("warmth", 0.5) >= 0.45
    still = f.get("motion", 0.15) < 0.3
    return {
        "light": "dark" if dark else "bright",
        "heat": "warm" if warm else "cold",
        "pace": "still" if still else "moving",
        "company": "together" if f.get("presence", 0) > 0.5 else "alone",
    }


def _subject(state: dict, p: dict) -> str:
    """What the song is about: your typed line first, then the pads, then the room."""
    if state.get("text", "").strip():
        return state["text"].strip().rstrip(".")[:40]
    for group in ("emotion", "symbol", "feeling"):
        ids = state.get("pads", {}).get(group) or []
        if ids:
            return ids[0].replace("-", " ")
    return {
        ("dark", "warm"): "amber light",
        ("dark", "cold"): "blue hour",
        ("bright", "warm"): "morning",
        ("bright", "cold"): "white noise",
    }.get((p["light"], p["heat"]), "quiet")


def _similar(a: str, b: str) -> bool:
    """Do two lines share a real word? Compared on five-letter stems, ignoring
    the small words that carry no image."""
    def stems(s: str) -> set[str]:
        return {w[:5] for w in s.replace(",", " ").replace(".", " ").split() if len(w) > 4}
    return bool(stems(a) & stems(b))


class Lyricist:
    def __init__(self) -> None:
        self.used: set[str] = set()
        self.url = os.environ.get("LYRICS_URL", "").strip()
        self.model = os.environ.get("LYRICS_MODEL", "gpt-4o-mini")
        self.key = os.environ.get("LYRICS_KEY", "")
        self.last: str = ""

    # ---------------------------------------------------------------- public
    def write(self, state: dict, features: dict, caption: str, mode: str = "song",
              name: str = "") -> str:
        """One movement's lyrics, with section tags the engine understands."""
        p = palette(features)
        rng = random.Random(state.get("seed", 0) * 31 + int(features.get("arousal", 0) * 100))

        if self.url:
            try:
                text = self._from_model(state, features, p, caption, mode, name)
                if text:
                    self.last = text
                    return text
            except Exception:
                pass  # a model that is down must not stop the music

        if mode == "musical":
            text = self._scene(rng, state, features, p, name)
        else:
            text = self._song(rng, state, p)
        self.last = text
        return text

    def _scene(self, rng: random.Random, state: dict, features: dict, p: dict,
               name: str) -> str:
        """Sung dialogue: the room, described out loud, as it is being filmed."""
        cast = name or ("she" if p["company"] == "together" else "he")
        label = name or cast.capitalize()
        # one line each from light, temperature and pace; the fourth line is the
        # state of the moment, so the verse never says the same thing twice
        lines = self._pick(rng, [p["light"], p["heat"], p["pace"]], 3, BANK=STAGE)
        if features.get("motion", 0) > 0.45:
            state = "And it moves, it actually moves"
        elif features.get("presence", 0) > 0.6:
            state = f"{label} is in the frame and the frame is a stage"
        else:
            state = rng.choice(["And nobody is watching, which is the point",
                                "And the room is the only witness"])
        lines.append(state)
        beat = rng.choice(BEATS)
        beat2 = rng.choice([b for b in BEATS if b != beat])
        text = (
            "[Verse]\n" + "\n".join(lines) +
            f"\n\n[Chorus]\n{beat}\n{beat}\n{beat2}" +
            f"\n\n[Bridge]\n(and {cast} says nothing, and nothing is a line)" +
            f"\n\n[Outro]\n{beat}"
        )
        return text

    def _song(self, rng: random.Random, state: dict, p: dict) -> str:
        subject = _subject(state, p)
        verse = self._pick(rng, [p["light"], p["heat"], p["pace"]], 4)
        hook = rng.choice(HOOKS).format(s=subject, S=subject.capitalize())
        close = rng.choice(CLOSERS)
        tag = "[Verse]\n" + "\n".join(verse)
        chorus = "[Chorus]\n" + "\n".join([hook, hook, f"{subject.capitalize()} {close}"])
        return f"{tag}\n\n{chorus}\n\n[Outro]\n{hook}"

    def _pick(self, rng: random.Random, groups: list[str], n: int,
              BANK: dict | None = None) -> list[str]:
        """Draw unused lines, preferring the room's actual palette."""
        bank = BANK if BANK is not None else globals()["BANK"]
        pool: list[str] = []
        for g in groups:
            pool.extend(bank.get(g, []))
        fresh = [x for x in pool if x not in self.used]
        if len(fresh) < n:  # everything has been sung: start the bank again
            self.used.clear()
            fresh = pool
        # keep the palette order so the verse moves dark -> warm -> still
        by_group = [[x for x in bank.get(g, []) if x in fresh] for g in groups]
        out: list[str] = []
        i = 0
        while len(out) < n and any(by_group):
            g = by_group[i % len(by_group)]
            if g:
                cand = g.pop(rng.randrange(len(g)))
                # two lines that say "hold" and "holding its breath" are one line:
                # a verse must not repeat itself in different words
                if not any(_similar(cand, prev) for prev in out):
                    out.append(cand)
            i += 1
            if sum(len(x) for x in by_group) == 0:
                break
        self.used.update(out)
        return out[:n]

    # ----------------------------------------------------------- optional LLM
    def _from_model(self, state: dict, features: dict, p: dict, caption: str,
                    mode: str = "song", name: str = "") -> str:
        if mode == "musical":
            ask = (
                "You write sung dialogue for a musical. The lyric describes the live "
                "moment being filmed, in present tense, third person, so it plays as a "
                "scene: short concrete lines, one stage direction in parentheses. Reply "
                "with lyrics only using [Verse], [Chorus], [Bridge] tags, at most 12 lines."
            )
        else:
            ask = (
                "You write lyrics for a song. Reply with lyrics only, using [Verse], "
                "[Chorus] section tags, no commentary, at most 10 short lines total, "
                "concrete images, no rhyming dictionary cliches."
            )
        prompt = (
            f"{ask}\n\n"
            f"Song style: {caption}\n"
            f"Room right now: {p['light']} light, {p['heat']} temperature, "
            f"{'still' if p['pace'] == 'still' else 'restless'}, "
            f"{'someone present' if p['company'] == 'together' else 'alone'}.\n"
            f"Subject: {_subject(state, p)}"
            + (f"\nThe person on camera is called {name}." if name else "")
            + (f"\nTheir recent posts, for tone and subject:\n{state['history']}"
               if state.get("history") else "")
        )
        body = json.dumps({
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.9,
            "max_tokens": 300,
        }).encode()
        req = urllib.request.Request(
            self.url,
            data=body,
            headers={"content-type": "application/json", **({"authorization": f"Bearer {self.key}"} if self.key else {})},
        )
        with urllib.request.urlopen(req, timeout=12) as r:
            data = json.load(r)
        text = data["choices"][0]["message"]["content"].strip()
        return text if "[Verse]" in text or "[" in text else f"[Verse]\n{text}"
