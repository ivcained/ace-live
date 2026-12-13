"""The vocabulary you can click. One source of truth, served to the browser.

Every pad carries a caption fragment the music model reads, plus optional
musical overrides. Pads are additive: what you click stacks into one caption.
"""

EMOTIONS = [
    {"id": "joy", "label": "Joy", "block": "Happy, open, sunlit", "bpm": 112, "valence": 0.6},
    {"id": "melancholy", "label": "Melancholy", "block": "Melancholy, minor-key, restrained", "bpm": 76, "valence": -0.5},
    {"id": "longing", "label": "Longing", "block": "Yearning, unresolved chords, held notes", "bpm": 72, "valence": -0.2},
    {"id": "awe", "label": "Awe", "block": "Wide, cinematic, reverent", "bpm": 84, "valence": 0.3},
    {"id": "tension", "label": "Tension", "block": "Tense, dissonant, uneasy", "bpm": 104, "valence": -0.4},
    {"id": "tenderness", "label": "Tenderness", "block": "Tender, close, unhurried", "bpm": 68, "valence": 0.35},
    {"id": "defiance", "label": "Defiance", "block": "Defiant, hard-edged, confrontational", "bpm": 128, "valence": -0.1},
    {"id": "serenity", "label": "Serenity", "block": "Serene, still, spacious", "bpm": 62, "valence": 0.4},
]

# Colour is a real musical control here, not decoration: hue picks the key and the timbre.
COLORS = [
    {"id": "ember", "label": "Ember", "hex": "#e0492b", "key": "F major", "block": "warm analog synths, saturated low mids"},
    {"id": "amber", "label": "Amber", "hex": "#e0a020", "key": "B\u266d major", "block": "brass warmth, tape saturation"},
    {"id": "gold", "label": "Gold", "hex": "#e8c86a", "key": "E\u266d major", "block": "glockenspiel, bright bells, clean guitars"},
    {"id": "moss", "label": "Moss", "hex": "#6f8a3c", "key": "G major", "block": "acoustic folk textures, felt piano"},
    {"id": "sage", "label": "Sage", "hex": "#9dbc9a", "key": "D major", "block": "airy mallets, breathy pads"},
    {"id": "ice", "label": "Ice", "hex": "#7fd4e8", "key": "A minor", "block": "glassy leads, crystalline highs, gated reverb"},
    {"id": "cobalt", "label": "Cobalt", "hex": "#3d5ed8", "key": "C minor", "block": "deep sub, cold pads, wide stereo"},
    {"id": "violet", "label": "Violet", "hex": "#8f6bd8", "key": "F\u266f minor", "block": "detuned analog, slow chorus, smoky"},
]

# Symbols are arrangement instructions: they change the shape of the section.
SYMBOLS = [
    {"id": "sun", "label": "\u2600", "name": "Sun", "block": "open arrangement, everything in, wide and bright"},
    {"id": "moon", "label": "\u263e", "name": "Moon", "block": "sparse and nocturnal, long reverb tails"},
    {"id": "spark", "label": "\u2727", "name": "Spark", "block": "arpeggiated detail, small bright accents"},
    {"id": "tide", "label": "\u301c", "name": "Tide", "block": "swelling dynamics, ebb and flow every four bars"},
    {"id": "pulse", "label": "\u25b6", "name": "Pulse", "block": "steady four-on-the-floor pulse, hypnotic repetition"},
    {"id": "bloom", "label": "\u2726", "name": "Bloom", "block": "gradual build into a wide chorus"},
    {"id": "machine", "label": "\u2318", "name": "Machine", "block": "mechanical rhythm, sequenced and precise"},
    {"id": "void", "label": "\u25cb", "name": "Void", "block": "near silence, one sustained tone, huge space"},
]

FEELINGS = [
    {"id": "euphoric", "label": "Euphoric", "block": "euphoric, rising, hands in the air"},
    {"id": "restless", "label": "Restless", "block": "restless, twitchy hi-hats, restless chord changes"},
    {"id": "weightless", "label": "Weightless", "block": "weightless, floating, no clear downbeat"},
    {"id": "bruised", "label": "Bruised", "block": "bruised, worn, close-miked and quiet"},
    {"id": "electric", "label": "Electric", "block": "electric, fizzy, overdriven"},
    {"id": "holy", "label": "Holy", "block": "holy, choral pads, cathedral space"},
    {"id": "feral", "label": "Feral", "block": "feral, raw percussion, unpolished"},
    {"id": "nostalgic", "label": "Nostalgic", "block": "nostalgic, warm tape, half-remembered melody"},
    {"id": "underwater", "label": "Underwater", "block": "underwater, filtered, muffled lows"},
    {"id": "sunburnt", "label": "Sunburnt", "block": "sunburnt, hazy, lazy backbeat"},
    {"id": "wired", "label": "Wired", "block": "wired, tight, relentless sixteenths"},
    {"id": "sleepwalking", "label": "Sleepwalking", "block": "sleepwalking, slow, slightly off-grid"},
]

# (low energy -> high energy) x (dark -> bright) genre grid.
GENRES = {
    "calm_bright": "ambient, warm pads, felt piano, no percussion",
    "calm_dark": "slowcore, muted piano, room noise",
    "mid_bright": "downtempo, live drums, warm bass, electric piano",
    "mid_dark": "trip hop, dusty breaks, low strings",
    "high_bright": "synth pop, punch drums, bright arpeggios, wide chorus",
    "high_dark": "darkwave, cold bass, gated drums",
    "peak_bright": "nu-disco, slap bass, four-on-the-floor, stacked harmonies",
    "peak_dark": "industrial breakbeat, distorted percussion, sirens",
}

PAD_GROUPS = [
    {"id": "emotion", "label": "Emotion", "single": False, "pads": EMOTIONS},
    {"id": "color", "label": "Colour", "single": True, "pads": COLORS},
    {"id": "symbol", "label": "Symbol", "single": False, "pads": SYMBOLS},
    {"id": "feeling", "label": "Feeling", "single": False, "pads": FEELINGS},
]


def all_pads():
    return {"groups": PAD_GROUPS}


def lookup(group_id, pad_id):
    for g in PAD_GROUPS:
        if g["id"] == group_id:
            for p in g["pads"]:
                if p["id"] == pad_id:
                    return p
    return None
