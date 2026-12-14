# The two engines

The app has two sound engines and a switch in the transport. This is not a
feature toggle: they answer different questions, and neither can do the other's
job. Every number below was measured on this M5 Air with the machine otherwise
idle.

| | **Live** (MRT2) | **Song** (ACE) |
| --- | --- | --- |
| Model | `mrt2_small`, 282M params | ACE Music V1 Flash |
| First sound | **0.5 s** | 10-15 s |
| Throughput | **1.5-1.85x real time** | 1.6x at 8 steps |
| Reacts to the camera | within one 480 ms chunk | at the next movement, ~40 s |
| Sings written words | **no** (vocal-like, unintelligible) | **yes** (transcribed correctly by Whisper) |
| Memory | ~1.3 GB | ~3 GB |
| License | Apache-2.0 code, CC-BY-4.0 weights | Apache-2.0 |

So: **Live is the instrument, Song is the song.** Move in front of the camera and
Live answers immediately. Press Song and wait, and you get a minute of music with
lyrics that describe what the camera saw.

## Why the live engine is the one that changed the product

Before MRT2, the app was honest but awkward: it could only produce a minute of
music every forty seconds, so it worked in movements and used a drone to cover
the gaps. That is a radio station, not an instrument.

MRT2 makes it an instrument. A 480 ms chunk is rendered in ~260 ms, so the
browser always has more audio than it needs, and a camera movement or a pad click
is audible in the next chunk or two. The drone is still there as a safety net,
but it is no longer part of the sound.

## What was taken from space-jam, and what was not

Taken:

- **the streaming shape**: load the model once as a function, then carry `state`
  from call to call. This is what makes 480 ms chunks cheap.
- **the embedding blend** (`scene2music/audio.py:blend_style`): several text
  descriptions sound at once as a weighted sum of embeddings, renormalised to the
  unit sphere. A plain sum drifts off the manifold the model was trained on and
  comes out as noise. Reproduced in `server/mrt.py:blend()`.

Not taken:

- **their app layer**: YOLO person tracking, sticky instrument assignment per
  person, proximity-merge gestures. That answers "who is in the room". This app
  answers "what is the room like", and the six camera numbers already carry it.
  Adding people tracking would buy an interaction this app does not want.
- **their demo prompts and instrument pools**: tuned for a jazz jam, not for a
  room-as-stage.

## The two traps, both found the hard way

Both of these cost an hour and both produce silence or noise rather than an
error you can act on, so they are written down here.

**1. Pin mlx to 0.32.1.** The released `.mlxfn` files carry `0.32.1` in their
header. With mlx 0.32.5, `mx.import_function` dies with
`MemoryError: std::bad_alloc`. With 0.31.2 it says `Unable to read N bytes from
file`. Neither message mentions a version.

```sh
uv pip install "magenta-rt[mlx]==2.0.2" "mlx==0.32.1"
```

**2. Use `MagentaRT2Mlx`, not `MagentaRT2Mlxfn`.** The mlxfn path is faster (2.5x
vs 1.85x) but with the published weights it ignores the style embedding and emits
noise: zero-crossing rate 0.49 (white noise) and a waveform correlation of 0.94
against *unconditional* output. Exporting a fresh mlxfn from the checkpoint with
the installed code does not fix it either. The checkpoint path gives real audio:
different prompts correlate at ~0.00 and zcr drops to 0.004 for a slow piano
prompt. 0.65x of speed is not worth a silent stream.

**3. MLX is thread-local.** `there is no Stream(gpu, 1) in current thread`.
asyncio's `to_thread` is a pool, so chunks land on different threads and fail.
The model must own one dedicated thread for its life; `server/mrt.py` does this
with a job queue.

## Setup

```sh
uv pip install "magenta-rt[mlx]==2.0.2" "mlx==0.32.1"
mrt models init                    # MusicCoCa + SpectroStream resources
mrt models download mrt2_small     # 443 MB
```

Models land in `~/Documents/Magenta/magenta-rt-v2/`.

## Check it yourself

```sh
./.venv/bin/python scripts/mrt_probe.py
```

That prints throughput at five chunk sizes, then measures how much of a style
change lands in the first chunk after the swap: spectral shape and waveform
correlation across the boundary.
