# ACE Live

A camera you can play. Your face and your room conduct a generative music model
that writes whole songs, with lyrics, and you click moods, colours, symbols and
feelings on top.

Video never leaves the machine. The browser reads your face with MediaPipe and
sends six numbers; the model only ever receives a caption, a lyric sheet, a tempo
and a key.

![the instrument](ui.png)

## What it is

[ACE Music V1 Flash](https://github.com/ACE-Music/ACE-Music-V1-Flash) writes full
songs, locally, faster than they play. This is a conductor for it: a way to play
it live instead of typing a prompt and waiting.

- **Light** in the room picks dark and low-passed against bright and open.
- **Colour temperature** picks the key, warm against cold.
- **Your face** picks major or minor, and how much your jaw, brows and eyes move
  picks the tempo.
- **Movement** in frame adds percussion.
- **No face** is not a failure: the room still conducts.

On top of that, 36 clickable pads: 8 emotions, 8 colours, 8 symbols, 12 feelings,
and a text field. They stack. A colour pad overrides the key. A typed line becomes
the chorus hook.

Lyrics are written locally from what is actually measured, so a dark warm still
room gets a different verse than a bright cold restless one. Set `LYRICS_URL` and
the words come from any OpenAI-compatible endpoint instead.

## Requirements

- macOS on Apple Silicon (built and measured on an M5 Air, 24 GB)
- ~12 GB of disk for the models, ~20 GB of RAM to run them
- Python 3.12, `uv`, Node (Node only to fetch MediaPipe once)

## Install

```sh
git clone https://github.com/ivcained/ace-live && cd ace-live

# 1. the music engine and its models (about 10 GB)
sh install.sh

# 2. this app
uv venv --python 3.12 .venv
uv pip install fastapi 'uvicorn[standard]' httpx numpy

# 3. the face tracking runtime, vendored so nothing loads from a CDN at run time
npm i --no-save @mediapipe/tasks-vision
node -e "
const fs=require('fs'), p='web/vendor/mediapipe';
fs.mkdirSync(p+'/wasm',{recursive:true}); fs.mkdirSync(p+'/models',{recursive:true});
const d='node_modules/@mediapipe/tasks-vision';
fs.copyFileSync(d+'/vision_bundle.mjs', p+'/vision_bundle.mjs');
for (const f of ['vision_wasm_internal.js','vision_wasm_internal.wasm','vision_wasm_module_internal.js','vision_wasm_module_internal.wasm'])
  fs.copyFileSync(d+'/wasm/'+f, p+'/wasm/'+f);
fs.copyFileSync(d+'/LICENSE', p+'/LICENSE');
"
curl -sfL -o web/vendor/mediapipe/models/face_landmarker.task \
  https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task
```

## Run

```sh
./run.sh          # engine, models, app
```

Open <http://127.0.0.1:7777>, press **Start**, allow the camera. The engine needs
about 70 s to load 10 GB of weights the first time. The first movement takes about
22-31 s to write, then sound starts. `space` starts and stops.

## Two engines

There is a **Live / Song** switch in the transport, and it is the most important
control in the app.

| | Live (MRT2) | Song (ACE) |
| --- | --- | --- |
| First sound | 0.5 s | 10-15 s |
| Throughput | 1.5-1.85x real time | 1.6x at 8 steps |
| Camera moves it | next 480 ms chunk | next movement, ~40 s |
| Sings words | no | **yes** |

**Live is the instrument; Song is the song.** Live streams continuously and the
room is audible almost immediately. Song renders a minute of music with real
sung lyrics, so it works in movements. The transport starts on Live.

Full detail, including the two traps that cost an hour each (pin `mlx==0.32.1`,
and use `MagentaRT2Mlx` rather than `MagentaRT2Mlxfn` or you get noise): see
[`docs/engines.md`](docs/engines.md).

Live needs one extra install and a 443 MB model:

```sh
uv pip install "magenta-rt[mlx]==2.0.2" "mlx==0.32.1"
mrt models init && mrt models download mrt2_small
```

Without them the app runs Song only and the Live side of the switch reports why.

## What this machine can actually do (measured, M5 Air 24 GB)

These were taken with the machine otherwise idle. The engine is a GPU hog: if
anything else is rendering, every number here gets several times worse. The first
version of this app was tuned under exactly that load and concluded the chip could
not keep up at all.

| Setting | 60 s movement | First audio | Real time |
| --- | --- | --- | --- |
| 4 steps | 27.4 s | 10.6 s | 2.19x |
| **8 steps (default)** | 37.1 s | 14.4 s | 1.62x |
| 16 steps | 60.0 s | 22.8 s | 1.00x, no margin |
| 8 steps + `ABC_SCORE=1` | 20.9 s for 30 s | 16.6 s | 1.44x |

Vocals cost nothing measurable at 4 and 8 steps: the same caption with and
without a lyric sheet both came back at 2.19x. It was the diffusion steps and the
machine's load that cost time, not the singer.

At the default the engine finishes a movement with about 40% of its length to
spare, so the player never starves and a key-locked drone is only a safety net,
not part of the sound.

## Musical mode

The transport has two lyric modes. **Song** writes a verse and a chorus about the
room. **Musical** writes sung dialogue: the verse describes the moment as it is
being filmed, in present tense, third person, with a stage direction in the bridge,
and the caption asks for a cast-album arrangement instead of a band.

```
[Verse]
The clock above the door has stopped being useful
There is a coat on the chair that means someone stayed
Nobody moves and the moment gets bigger
ivc is in the frame and the frame is a stage

[Chorus]
And the scene goes on, and the scene is the song
```

Every line is chosen from what is measured: a dark room gets the dark lines, a
warm one gets the warm ones, and the fourth line is the state of the moment itself.

## Vocals
ACE takes `lyrics` with `[Verse]` and `[Chorus]` tags, so a movement can have a
singer. `server/lyricist.py` writes the words from the same state that writes the
caption: brightness, colour temperature, movement, whether someone is in frame,
and whatever you typed. It is deterministic and local.

Two things matter for getting a voice out of it:

1. The caption must name a voice, or you get the same arrangement as an
   instrumental. The default appends a lead-vocal descriptor.
2. The voice must be early in the caption. `intimate female lead vocal, breathy,
   upfront in the mix, slowcore, muted piano` sings; `slowcore, muted piano, deep
   sub, warm analog` buries it.

Vocals cost time: the language model writes sung tokens as well as musical ones,
so a movement is slower than the same movement instrumental. The **Vocals** button
in the transport switches between the two so you can hear the difference.

## Everything you hear is saved

Each movement is written to `sessions/<date-time>/` as a 16-bit 48 kHz WAV the
moment it finishes, named after its caption and tempo, with a `session.json`
recording the lyrics, which pads were pressed, and what the camera was doing. The
**wav** link in the Movements list downloads it. This is the exact PCM the browser
played, not a re-render, so the file and the performance are the same thing.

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
- **Text**: appended verbatim to the caption, and becomes the chorus hook.
- **Lock pads**: pads win over the camera; the camera still sets tempo.

## Tuning

Environment variables, set before `./run.sh`:

| Variable | Default | Meaning |
| --- | --- | --- |
| `MOVEMENT_SECONDS` | 60 | length of one movement |
| `VOCALS` | 1 | `0` for instrumental only |
| `DIT_STEPS` | 8 | 4 is fastest, 16 is the full recipe and has no time margin |
| `ABC_SCORE` | 0 | `1` writes an ABC score first: more structure, about 12 s slower |
| `PREBUFFER_SECONDS` | 6 | how much of a movement to hold before starting to play |
| `LEAD_SECONDS` | 26 | how early to start the next movement before the current runs out |
| `LYRICS_URL` | unset | OpenAI-compatible endpoint that writes the lyrics |
| `LYRICS_KEY` | unset | bearer token for it |
| `LYRICS_MODEL` | `gpt-4o-mini` | model name for it |

`server/director.py` holds every mapping: the energy words, the genre grid, and
how far a key may move per movement. `server/pads.py` is the vocabulary: add
pads, rewrite captions, change which key a colour means. `server/lyricist.py` is
the words.

## Files

```
server/main.py      FastAPI: page, websocket, movement loop, PCM pump
server/director.py  camera features + pads -> musical state -> caption
server/lyricist.py  state -> verse and chorus, local by default
server/pads.py      the vocabulary you click (one source of truth)
server/ace.py       client for the acemusic HTTP API on :23765
server/record.py    writes each movement to sessions/ as a WAV
web/app.js          MediaPipe face landmarks -> 6 features, Web Audio scheduler
web/style.css       the instrument surface
```

## The honest limit, and the way past it

This Mac cannot write music in realtime. Two ways to change that:

1. **A faster box.** The same code against a CUDA machine (PyTorch, vLLM) turns
   the 22 s first-audio into 2-3 s and movements into seconds-long segments.
   Nothing in `web/` changes; only the engine host.
2. **A smaller model for the immediate layer.** Keep ACE for movements and add a
   tiny always-on model (a 1-3 s loop generator) that reacts within a second,
   with ACE fading in underneath. That is a second engine, not a config flag.

## Credits

Built on [ACE Music V1 Flash](https://github.com/ACE-Music/ACE-Music-V1-Flash)
(Apache-2.0) and [MediaPipe](https://github.com/google-ai-edge/mediapipe)
(Apache-2.0). See `NOTICE`. Licensed Apache-2.0.

## Engine notes

- API docs: <https://github.com/ACE-Music/ACE-Music-V1-Flash/blob/main/docs/API.md>
- Engine log: `/tmp/acemusic-service.log`
- `~/.local/bin/acemusic profile` benchmarks this machine properly
- Free memory when done: `curl -X POST http://127.0.0.1:23765/api/shutdown`
