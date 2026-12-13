# ACE Live

Camera in, songs out. A local instrument: your face and your room conduct a
generative model that writes whole songs, and you can click moods, colours,
symbols and feelings on top of it.

Nothing leaves the machine. The video is analysed in the browser and discarded;
the model only ever receives a caption, a tempo and a key.

![the instrument](ui.png)

## Run

```sh
./run.sh          # engine, models, app
```

Open <http://127.0.0.1:7777>, press **Start**, allow the camera. The engine
needs about 70 s to load 10 GB of weights the first time. The first movement
takes about 22-31 s to write, then sound starts.

## What this machine can actually do (measured, M5 Air 24 GB)

| | |
| --- | --- |
| First audio of a movement | 22-31 s |
| 45 s movement, end to end | ~31 s wall, keeps ahead of playback |
| 60 s movement, end to end | ~35-60 s wall, drifts when the chip throttles |
| Full-quality settings (16 steps, score first, staged) | 127 s wall for 60 s, first audio at 71 s |

So: not realtime. ACE itself flags this chip as "audio models render a window
more slowly than it plays" and switches to *staged* mode, which writes the whole
song before any audio exists. Unstaged, with the score stage off and 4 diffusion
steps, it keeps up with playback. That is what this app runs.

The consequence for the design: the unit is a **movement** of about a minute, not
a beat. The camera shapes the next movement; the player crossfades into it. When
the engine falls behind, a key-locked drone holds the gap so it reads as a rest,
not a dropout.

## Everything you hear is saved

Each movement is written to `sessions/<date-time>/` as a 16-bit 48 kHz WAV the
moment it finishes, named after its caption and tempo, with a `session.json`
recording which pads were pressed and what the camera was doing. The **wav** link
in the Movements list downloads it. This is the exact PCM the browser played, not
a re-render, so the file and the performance are the same thing.

Drop them into a DAW, cut the good 20 seconds, or keep the whole session folder.

## What each signal does

| Camera | Musical result |
| --- | --- |
| Valence (smile vs frown, mouth width) | major or minor, the genre grid |
| Arousal (jaw, brows, eye openness) | tempo 58-150, energy wording |
| Motion (whole-frame luminance delta) | percussion density, "busy" |
| Warmth (hue of the room) | key choice inside major or minor, analog vs digital |
| Brightness (measured light) | dark and low-passed vs bright and open |

No face in frame is not a failure: the room takes over, and light and movement
still conduct.

## What each pad group does

- **Emotion**: words the model reads, plus a tempo pull.
- **Colour**: the strongest key intent. Pressing a colour sets the key at the next
  movement; the caption gets that colour's timbre.
- **Symbol**: arrangement instructions, not decoration. `Moon` is sparse and
  nocturnal, `Sun` is everything at once, `Void` is one sustained tone.
- **Feeling**: adjective stack, any number of them.
- **Text**: appended verbatim to the caption.
- **Lock pads**: pads win over the camera; the camera still sets tempo.

## Tuning

Environment variables, set before `./run.sh`:

| Variable | Default | Meaning |
| --- | --- | --- |
| `MOVEMENT_SECONDS` | 60 | length of one movement |
| `DIT_STEPS` | 4 | diffusion steps. 8 is a bit better sounding and a bit slower, 16 is the full recipe and will drift |
| `ABC_SCORE` | 0 | `1` writes an ABC score first: more structure, about 12 s slower per movement |
| `PREBUFFER_SECONDS` | 6 | how much of a movement to hold before starting to play |
| `LEAD_SECONDS` | 26 | how early to start the next movement before the current runs out |

`server/director.py` holds every mapping: the energy words, the genre grid, and
how far a key may move per movement. `server/pads.py` is the vocabulary: add
pads, rewrite captions, change which key a colour means.

## Files

```
server/main.py      FastAPI: page, websocket, movement loop, PCM pump
server/director.py  camera features + pads -> musical state -> caption
server/pads.py      the vocabulary you click (one source of truth)
server/ace.py       client for the acemusic HTTP API on :23765
server/record.py    writes each movement to sessions/ as a WAV
web/app.js          MediaPipe face landmarks -> 6 features, Web Audio scheduler
web/style.css       the instrument surface
```

## The honest limit, and the way past it

This Mac cannot write music in realtime. Two ways to change that:

1. **A faster box.** The same code against a CUDA machine (`--backend pytorch`,
   vLLM) turns the 22 s first-audio into 2-3 s and movements into seconds-long
   segments. Nothing in `web/` changes; only the engine host.
2. **A smaller model for the immediate layer.** Keep ACE for movements and add a
   tiny always-on model (a 1-3 s loop generator) that reacts within a second,
   with ACE fading in underneath. That is a second engine, not a config flag.

## Engine notes

- API docs: <https://github.com/ACE-Music/ACE-Music-V1-Flash/blob/main/docs/API.md>
- Engine log: `/tmp/acemusic-service.log`
- `~/.local/bin/acemusic profile` benchmarks this machine properly
- Free memory when done: `curl -X POST http://127.0.0.1:23765/api/shutdown`
