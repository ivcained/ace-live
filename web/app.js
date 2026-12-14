// ACE Live · camera -> features -> conductor -> movements -> gapless audio.
import { FaceLandmarker, FilesetResolver } from '/vendor/mediapipe/vision_bundle.mjs';

const $ = (id) => document.getElementById(id);
const clamp = (x, a = 0, b = 1) => Math.min(b, Math.max(a, x));
const lerp = (a, b, t) => a + (b - a) * t;
const SR = 48000;
const XFADE = 0.3;

// --------------------------------------------------------------- websocket
let ws = null;
let connected = false;
const outbox = [];

function connect() {
  ws = new WebSocket(`ws://${location.host}/ws`);
  ws.binaryType = 'arraybuffer';
  ws.onopen = () => { connected = true; flush(); };
  ws.onclose = () => { connected = false; setTimeout(connect, 1200); };
  ws.onerror = () => { connected = false; };
  ws.onmessage = (ev) => {
    if (typeof ev.data === 'string') onMessage(JSON.parse(ev.data));
    else onAudio(ev.data);
  };
}
function send(obj) {
  const s = JSON.stringify(obj);
  if (connected && ws.readyState === 1) ws.send(s);
  else outbox.push(s);
}
function flush() {
  while (outbox.length && ws.readyState === 1) ws.send(outbox.shift());
}

// ------------------------------------------------------------------- audio
const audio = {
  ctx: null,
  master: null,
  queue: [],           // {data: Float32Array interleaved, offset, sid}
  buses: new Map(),    // sid -> GainNode
  activeSid: null,
  nextAt: 0,
  startAt: 0,
  playing: false,
  buffered: 0,
  pendingSid: null,
  drone: null,
};

function ensureCtx() {
  if (audio.ctx) return;
  const ctx = new (window.AudioContext || window.webkitAudioContext)({ sampleRate: SR, latencyHint: 'interactive' });
  const master = ctx.createGain();
  master.gain.value = 0.9;
  const comp = ctx.createDynamicsCompressor();
  comp.threshold.value = -10;
  comp.ratio.value = 3;
  master.connect(comp).connect(ctx.destination);
  audio.ctx = ctx;
  audio.master = master;
  audio.nextAt = ctx.currentTime + 0.06;
  audio.startAt = audio.nextAt;
  setInterval(pumpAudio, 18);
  setInterval(updateClock, 250);
}

function busFor(sid) {
  let g = audio.buses.get(sid);
  if (!g) {
    g = audio.ctx.createGain();
    g.gain.value = 0;
    g.connect(audio.master);
    audio.buses.set(sid, g);
  }
  return g;
}

function onAudio(buf) {
  if (!audio.ctx) ensureCtx();
  const f32 = new Float32Array(buf.byteLength / 4);
  const dv = new DataView(buf);
  for (let i = 0; i < f32.length; i++) f32[i] = dv.getFloat32(i * 4, true);
  // the live engine sends bare stereo frames with no segment of their own, so it
  // gets one bus for the whole session and never crossfades into itself
  const sid = audio.pendingSid || 'live';
  audio.queue.push({ data: f32, offset: 0, sid });
  if (audio.ctx.state === 'suspended' && audio.playing) audio.ctx.resume();
}

function pumpAudio() {
  if (!audio.ctx || !audio.queue.length) return;
  const ctx = audio.ctx;
  if (audio.nextAt < ctx.currentTime + 0.05) audio.nextAt = ctx.currentTime + 0.05;
  // never run a long way ahead: the conductor's changes should land within a movement
  if (audio.nextAt - ctx.currentTime > 45) return;

  const head = audio.queue[0];
  const totalFrames = head.data.length / 2;
  const availFrames = totalFrames - head.offset;
  if (availFrames <= 0) { audio.queue.shift(); return; }

  const frames = Math.min(availFrames, Math.floor(SR * 0.35));
  const ab = ctx.createBuffer(2, frames, SR);
  const L = ab.getChannelData(0);
  const R = ab.getChannelData(1);
  const src = head.data;
  for (let i = 0; i < frames; i++) {
    L[i] = src[(head.offset + i) * 2];
    R[i] = src[(head.offset + i) * 2 + 1];
  }

  const t = Math.max(audio.nextAt, ctx.currentTime + 0.02);
  const node = ctx.createBufferSource();
  node.buffer = ab;
  const bus = busFor(head.sid);

  if (!audio.started) {
    audio.started = true;
    audio.startAt = t;
  }

  if (audio.activeSid !== head.sid) {
    // crossfade: new movement in, old one out, both ramped, never a click
    bus.gain.cancelScheduledValues(t);
    bus.gain.setValueAtTime(0, t);
    bus.gain.linearRampToValueAtTime(1, t + XFADE);
    const old = audio.activeSid && audio.buses.get(audio.activeSid);
    if (old) {
      old.gain.cancelScheduledValues(t);
      old.gain.setValueAtTime(old.gain.value, t);
      old.gain.linearRampToValueAtTime(0, t + XFADE);
    }
    audio.activeSid = head.sid;
  }

  node.connect(bus);
  node.start(t);
  audio.nextAt = t + frames / SR;
  head.offset += frames;
  audio.buffered += frames;
  if (head.offset >= totalFrames) audio.queue.shift();
}

// -------------------------------------------------------------- rest drone
// Between movements there is a hole: the engine is single-track and needs ~20 s.
// The drone fills it in the current key, so silence reads as a rest, not a bug.
const NOTE = { C: 0, 'C#': 1, Db: 1, D: 2, 'D#': 3, Eb: 3, E: 4, F: 5, 'F#': 6, Gb: 6, G: 7,
  'G#': 8, Ab: 8, A: 9, 'A#': 10, Bb: 10, B: 11 };

function makeDrone() {
  const ctx = audio.ctx;
  const g = ctx.createGain();
  g.gain.value = 0;
  const lp = ctx.createBiquadFilter();
  lp.type = 'lowpass';
  lp.frequency.value = 520;
  lp.Q.value = 0.6;
  const oscs = [];
  for (const [mul, detune, level] of [[1, -4, 0.5], [1, 5, 0.4], [1.5, 0, 0.3], [2, 3, 0.22]]) {
    const o = ctx.createOscillator();
    o.type = 'triangle';
    o.detune.value = detune;
    const og = ctx.createGain();
    og.gain.value = level;
    o.connect(og).connect(lp);
    o.start();
    oscs.push({ o, mul });
  }
  const lfo = ctx.createOscillator();
  lfo.frequency.value = 0.07;
  const lfoGain = ctx.createGain();
  lfoGain.gain.value = 160;
  lfo.connect(lfoGain).connect(lp.frequency);
  lfo.start();
  lp.connect(g).connect(audio.master);
  return { gain: g, oscs, lp, key: null };
}

function tuneDrone(key) {
  if (!audio.drone || audio.drone.key === key) return;
  const n = NOTE[(key || 'C').split(' ')[0]];
  if (n === undefined) return;
  const midi = 48 + n;                       // C3 + interval
  const f = 440 * Math.pow(2, (midi - 69) / 12);
  for (const { o, mul } of audio.drone.oscs) o.frequency.value = f * mul;
  audio.drone.key = key;
}

let droneTarget = 0;
function setDrone(on, arousal) {
  if (!audio.ctx) return;
  if (!audio.drone) audio.drone = makeDrone();
  tuneDrone(currentKey);
  const want = on ? 0.035 + arousal * 0.05 : 0;
  if (Math.abs(want - droneTarget) < 0.004) return;
  droneTarget = want;
  const t = audio.ctx.currentTime;
  audio.drone.gain.gain.cancelScheduledValues(t);
  audio.drone.gain.gain.setTargetAtTime(want, t, 0.8);
  audio.drone.lp.frequency.setTargetAtTime(380 + arousal * 900, t, 1.2);
}

// -------------------------------------------------------------------- state
let engine = 'live';                     // live = MRT2 stream, song = ACE movements
let currentKey = 'C major';
const fmtTime = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`;

function updateClock() {
  if (!audio.ctx) return;
  const now = audio.ctx.currentTime;
  const ahead = Math.max(0, audio.nextAt - now);

  if (audio.playing && ahead < 0.25) {
    setDrone(true, lastFeat.arousal || 0.4);
    $('sRatio').textContent = 'rest · engine writing';
  } else {
    setDrone(false, 0);
    const played = Math.max(0, Math.min(now, audio.nextAt) - audio.startAt);
    $('sRatio').textContent = audio.playing ? `${fmtTime(played)} · ${ahead.toFixed(1)} s ahead` : 'stopped';
  }
}

// -------------------------------------------------------------------- pads
const selected = new Set();

function renderPads(data) {
  const host = $('groups');
  host.textContent = '';
  for (const g of data.groups) {
    const wrap = document.createElement('div');
    wrap.className = 'group';
    const head = document.createElement('div');
    head.className = 'group-head';
    const name = document.createElement('div');
    name.className = 'name';
    name.textContent = g.label;
    const hint = document.createElement('div');
    hint.className = 'hint';
    hint.textContent = g.single ? 'one at a time' : 'stack';
    head.append(name, hint);
    wrap.append(head);

    const grid = document.createElement('div');
    grid.className = 'pads' + (g.id === 'symbol' ? ' sym' : '');
    for (const p of g.pads) {
      const b = document.createElement('button');
      b.className = 'pad' + (g.id === 'color' ? ' color' : '') + (g.id === 'symbol' ? ' sym' : '');
      b.type = 'button';
      b.setAttribute('aria-pressed', 'false');
      b.dataset.group = g.id;
      b.dataset.id = p.id;

      if (p.hex) {
        b.style.setProperty('--pad-c', p.hex);
        const sw = document.createElement('span');
        sw.className = 'sw';
        sw.style.background = p.hex;
        b.append(sw);
      }
      if (g.id === 'symbol') {
        const gl = document.createElement('span');
        gl.className = 'gl';
        gl.textContent = p.label;
        b.append(gl);
      } else {
        const nm = document.createElement('span');
        nm.className = 'nm';
        nm.textContent = p.name || p.label;
        b.append(nm);
      }
      b.title = [p.name, p.block, p.key ? `key ${p.key}` : ''].filter(Boolean).join(' · ');
      b.onclick = () => {
        const k = `${g.id}:${p.id}`;
        if (g.single) for (const s of [...selected]) if (s.startsWith(g.id + ':')) selected.delete(s);
        if (selected.has(k)) selected.delete(k);
        else selected.add(k);
        send({ type: 'pad', group: g.id, id: p.id });
        syncPads();
      };
      grid.append(b);
    }
    wrap.append(grid);
    host.append(wrap);
  }
}

function syncPads() {
  for (const b of document.querySelectorAll('.pad')) {
    b.setAttribute('aria-pressed', selected.has(`${b.dataset.group}:${b.dataset.id}`) ? 'true' : 'false');
  }
}

// ------------------------------------------------------------------ camera
let landmarker = null;
const video = $('video');
const overlay = $('overlay');
const octx = overlay.getContext('2d', { alpha: true });
let stream = null;
let landmarkPoints = null;
let running = false;
let lastFrameAt = 0;
let prevGray = null;
let fpsWin = [];
let colorState = { hue: 0.5, sat: 0.4, light: 0.5 };
let motionSmooth = 0;
let lastFeat = { arousal: 0.4 };
let cameraOn = false;

async function startCamera() {
  stream = await navigator.mediaDevices.getUserMedia({
    video: { width: { ideal: 640 }, height: { ideal: 480 }, frameRate: { ideal: 30 } },
    audio: false,
  });
  video.srcObject = stream;
  await video.play();
  $('nofeed').style.display = 'none';
  sizeOverlay();
  cameraOn = true;
  $('fpsRead').textContent = 'starting';

  if (!landmarker) {
    const files = await FilesetResolver.forVisionTasks('/vendor/mediapipe/wasm');
    landmarker = await FaceLandmarker.createFromOptions(files, {
      baseOptions: { modelAssetPath: '/vendor/mediapipe/models/face_landmarker.task', delegate: 'GPU' },
      runningMode: 'VIDEO',
      numFaces: 1,
      outputFaceBlendshapes: true,
      outputFacialTransformationMatrixes: false,
    });
  }
  detectLoop();
}

function sizeOverlay() {
  overlay.width = video.videoWidth || 640;
  overlay.height = video.videoHeight || 480;
}

const off = document.createElement('canvas');
off.width = 48;
off.height = 36;
const offctx = off.getContext('2d', { willReadFrequently: true });

const BS = { smileL: 16, smileR: 17, browUpL: 1, browUpR: 2, jawOpen: 25,
  mouthFrownL: 44, mouthFrownR: 45 };

function analyzeFrame(ts) {
  const bs = {};
  if (landmarker && video.readyState >= 2) {
    const res = landmarker.detectForVideo(video, ts);
    landmarkPoints = res.faceLandmarks && res.faceLandmarks[0] ? res.faceLandmarks[0] : null;
    if (res.faceBlendshapes && res.faceBlendshapes[0]) {
      for (const c of res.faceBlendshapes[0].categories) bs[c.categoryName] = c.score;
    }
  } else {
    landmarkPoints = null;
  }

  offctx.drawImage(video, 0, 0, off.width, off.height);
  const px = offctx.getImageData(0, 0, off.width, off.height).data;
  const n = off.width * off.height;
  const gray = new Float32Array(n);
  let sumR = 0, sumG = 0, sumB = 0, lum = 0;
  for (let i = 0; i < n; i++) {
    const r = px[i * 4], g = px[i * 4 + 1], b = px[i * 4 + 2];
    gray[i] = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255;
    sumR += r; sumG += g; sumB += b; lum += gray[i];
  }
  lum /= n;
  let diff = 0;
  if (prevGray) {
    for (let i = 0; i < n; i++) diff += Math.abs(gray[i] - prevGray[i]);
    diff /= n;
  }
  prevGray = gray;
  motionSmooth = lerp(motionSmooth, clamp(diff * 9), 0.35);

  const r = sumR / n / 255, g = sumG / n / 255, b = sumB / n / 255;
  const mx = Math.max(r, g, b), mn = Math.min(r, g, b);
  const d = mx - mn;
  colorState = { hue: 0, sat: mx > 0 ? d / mx : 0, light: lum };
  if (d > 0) {
    let h;
    if (mx === r) h = ((g - b) / d) % 6;
    else if (mx === g) h = (b - r) / d + 2;
    else h = (r - g) / d + 4;
    colorState.hue = ((((h * 60) + 360) % 360)) / 360;
  }

  const hasFace = !!landmarkPoints;
  let valence = 0;
  let arousal = 0.3;

  if (hasFace) {
    const smile = ((bs.smileL || 0) + (bs.smileR || 0)) / 2;
    const frown = ((bs.mouthFrownL || 0) + (bs.mouthFrownR || 0)) / 2;
    const brow = ((bs.browUpL || 0) + (bs.browUpR || 0)) / 2;
    const jaw = bs.jawOpen || 0;
    const mouthWide = Math.abs((landmarkPoints[61]?.x ?? 0.5) - (landmarkPoints[291]?.x ?? 0.5));
    const eyeA = Math.abs((landmarkPoints[159]?.y ?? 0.5) - (landmarkPoints[145]?.y ?? 0.5));
    valence = clamp(smile * 1.25 - frown * 1.15 + mouthWide * 1.1 - 0.30, -1, 1);
    arousal = clamp(Math.abs(valence) * 0.55 + jaw * 0.7 + brow * 0.45 + eyeA * 2.2, 0, 1);
  } else {
    valence = clamp((colorState.light - 0.45) * 1.6, -1, 1);
    arousal = clamp(0.25 + motionSmooth * 0.6, 0, 1);
  }

  const warmth = clamp(0.5 + Math.cos(colorState.hue * Math.PI * 2) * 0.5 * colorState.sat * 1.4);
  const brightness = clamp(colorState.light * 1.15);

  const feat = {
    face: hasFace,
    valence: +valence.toFixed(3),
    arousal: +arousal.toFixed(3),
    motion: +motionSmooth.toFixed(3),
    warmth: +warmth.toFixed(3),
    brightness: +brightness.toFixed(3),
  };
  lastFeat = feat;

  octx.clearRect(0, 0, overlay.width, overlay.height);
  if (hasFace) {
    const w = overlay.width, h = overlay.height;
    octx.strokeStyle = 'rgba(217,255,74,0.5)';
    octx.lineWidth = 1.5;
    octx.beginPath();
    for (let i = 0; i < landmarkPoints.length; i += 3) {
      const p = landmarkPoints[i];
      const x = p.x * w, y = p.y * h;
      if (i === 0) octx.moveTo(x, y);
      else octx.lineTo(x, y);
    }
    octx.stroke();
  }
  $('tagMotion').textContent = `motion ${motionSmooth.toFixed(2)}`;
  $('tagLight').textContent = `light ${colorState.light.toFixed(2)}`;

  setMeter('Valence', feat.valence);
  setMeter('Arousal', feat.arousal);
  setMeter('Motion', feat.motion);
  setMeter('Warmth', feat.warmth);
  setMeter('Bright', feat.brightness);
  return feat;
}

function setMeter(name, v) {
  const fill = $('m' + name);
  const val = $('v' + name);
  if (name === 'Valence') {
    const half = Math.abs(v) * 50;
    fill.style.width = `${half}%`;
    fill.style.transform = v >= 0 ? 'translateX(0)' : `translateX(-${half * 2}%)`;
    fill.style.background = v >= 0 ? 'var(--signal)' : 'var(--cool)';
    val.textContent = (v >= 0 ? '+' : '') + v.toFixed(2);
  } else {
    fill.style.width = `${clamp(v) * 100}%`;
    val.textContent = v.toFixed(2);
  }
}

function detectLoop() {
  if (!running) return;
  const now = performance.now();
  if (now - lastFrameAt >= 33) {
    lastFrameAt = now;
    const live = cameraOn && video.readyState >= 2;
    const feat = analyzeFrame(now);
    send({ type: 'features', data: feat });
    if (live) {
      fpsWin.push(now);
      while (fpsWin.length && now - fpsWin[0] > 1000) fpsWin.shift();
      $('fpsRead').textContent = `${fpsWin.length} fps`;
    } else {
      fpsWin.length = 0;
      $('fpsRead').textContent = 'no feed';
    }
  }
  requestAnimationFrame(detectLoop);
}

// ------------------------------------------------------------------ server
let moveSeq = 0;

function escapeHtml(s) {
  // captions come from the local director; escaped anyway so no caption can inject markup
  return String(s).replace(/[&<>"']/g, (c) =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function onMessage(m) {
  switch (m.type) {
    case 'pads': renderPads(m.data); break;
    case 'state': onState(m); break;
    case 'pcm': audio.pendingSid = m.sid; break;
    case 'engine_status': {
      if (m.data && m.data.error) {
        $('engineText').textContent = 'MRT2: ' + m.data.error.slice(0, 40);
        $('engineDot').className = 'dot warn';
      }
      break;
    }
    case 'movement_queued': {
      currentKey = m.key || currentKey;
      tuneDrone(currentKey);
      $('caption').innerHTML = '<b>writing:</b> ' + escapeHtml(m.caption);
      if (m.lyrics) $('lyrics').textContent = m.lyrics;
      upsertRow(m.segment, 'writing', 1);
      break;
    }
    case 'movement_start': {
      $('caption').innerHTML = '<b>playing:</b> ' + escapeHtml(m.segment.caption);
      upsertRow(m.segment, 'writing', 1);
      break;
    }
    case 'movement_end': upsertRow(m.segment, m.segment.status, 0); break;
  }
}

// one row per movement, keyed by sid: queued, started and finished all update in place
const rows = new Map();

function upsertRow(seg, status, rank) {
  const log = $('log');
  let row = rows.get(seg.sid);
  if (!row) {
    row = document.createElement('div');
    row.className = 'row';
    row.dataset.rank = String(rank);
    const n = document.createElement('span');
    n.className = 'n';
    n.textContent = String(++moveSeq);
    const st = document.createElement('span');
    st.className = 's';
    const lat = document.createElement('span');
    lat.className = 'lat';
    const dl = document.createElement('a');
    dl.className = 'dl';
    dl.textContent = 'wav';
    dl.setAttribute('download', '');
    row.append(n, st, lat, dl);
    rows.set(seg.sid, row);
    // running work on top, finished work below it
    const top = log.querySelector('.row[data-rank="1"]');
    if (rank === 1 && top) top.after(row);
    else if (rank === 1) log.prepend(row);
    else log.append(row);
  }
  const st = row.querySelector('.s');
  st.className = 's ' + (seg.error ? 'bad' : rank === 1 ? 'run' : '');
  st.textContent = seg.error
    ? 'failed'
    : `${status}${seg.audio_seconds ? ` · ${seg.audio_seconds}s` : ''}`;
  row.querySelector('.lat').textContent = seg.first_pcm_latency
    ? `first ${seg.first_pcm_latency}s`
    : '';

  // the audio exists on disk once the movement ends: offer it
  const dl = row.querySelector('.dl');
  if (seg.saved && seg.saved.saved) {
    dl.href = `/audio/${seg.saved.folder}/${seg.saved.file}`;
    dl.title = seg.saved.file;
    dl.hidden = false;
  } else {
    dl.hidden = true;
  }

  const finished = [...rows.entries()].filter(([, r]) => r.dataset.rank === '0');
  for (const [, r] of finished.slice(5)) { r.remove(); rows.delete(r); }
}

function onState(m) {
  const d = m.director;
  currentKey = d.key || currentKey;
  if (m.engine && m.engine !== engine) engine = m.engine;
  for (const o of document.querySelectorAll('.mode[data-engine]')) {
    o.setAttribute('aria-pressed', String(o.dataset.engine === engine));
  }
  const liveOk = m.live && m.live.ready;
  const songOk = m.song_engine === 'ready';
  if (engine === 'live') {
    $('engineText').textContent = liveOk ? 'MRT2 live' : 'MRT2 off';
    $('engineDot').className = 'dot ' + (liveOk ? 'on' : 'warn');
  } else {
    $('engineText').textContent = songOk ? 'ACE ready' : `ACE ${m.song_engine}`;
    $('engineDot').className = 'dot ' + (songOk ? 'on' : 'warn');
  }
  $('faceText').textContent = cameraOn
    ? (d.face ? 'face tracked' : 'no face · room mode')
    : 'camera off';
  $('faceDot').className = 'dot ' + (cameraOn ? (d.face ? 'live' : 'warn') : '');
  $('sKey').textContent = d.key;
  $('sBpm').textContent = `${d.bpm} bpm`;
  $('sSeg').textContent = `${Math.round(m.movement_seconds)} s`;
  if (typeof m.vocals === 'boolean') {
    $('vocalBtn').setAttribute('aria-pressed', String(m.vocals));
    $('vocalState').textContent = m.vocals ? 'vocals on' : 'instrumental';
  }
  $('sMode').textContent = !m.playing ? 'stopped'
    : engine === 'live' ? (liveOk ? 'live' : 'starting')
    : (songOk ? 'rendering' : 'waiting for ACE');
  $('playBtn').textContent = m.playing ? 'Stop' : 'Start';
  $('playBtn').classList.toggle('stop', m.playing);

  if (!audio.playing) $('caption').innerHTML = '<b>next:</b> ' + escapeHtml(d.caption);

  const cam = $('cameraNote');
  if (cam && !cameraOn) cam.textContent = 'Camera is off';

  const err = $('err');
  if (m.error) { err.textContent = m.error; err.classList.add('on'); }
  else err.classList.remove('on');

  const want = new Set();
  for (const [g, ids] of Object.entries(d.pads || {})) for (const id of ids) want.add(`${g}:${id}`);
  if (want.size !== selected.size || [...want].some((k) => !selected.has(k))) {
    selected.clear();
    for (const k of want) selected.add(k);
    syncPads();
  }
}

// ------------------------------------------------------------------ input
$('playBtn').onclick = async () => {
  try {
  if (!audio.playing) {
    ensureCtx();
    audio.playing = true;
    audio.started = false;
    audio.nextAt = audio.ctx.currentTime + 0.1;
    audio.startAt = audio.nextAt;
    // tell the conductor first: the engine needs ~20 s to write the first window,
    // so nothing may wait on the camera or the audio device
    send({ type: 'play' });
    audio.ctx.resume().catch(() => {});
    if (!running) {
      running = true;
      startCamera().catch((e) => {
        $('cameraNote').textContent = 'No camera';
        $('nofeed').style.display = 'grid';
        $('fpsRead').textContent = 'no feed';
        $('err').textContent = `Camera: ${e.name || e.message}. Allow it in the site settings, then press Start again. The room still conducts.`;
        $('err').classList.add('on');
        requestAnimationFrame(detectLoop);
      });
    }
    $('playBtn').textContent = 'Stop';
    $('playBtn').classList.add('stop');
  } else {
    audio.playing = false;
    $('playBtn').textContent = 'Start';
    $('playBtn').classList.remove('stop');
    send({ type: 'stop' });
  }
  } catch (e) {
    $('err').textContent = `Start failed: ${e.message}`;
    $('err').classList.add('on');
  }
};

$('lockBtn').onclick = () => {
  const on = $('lockBtn').getAttribute('aria-pressed') !== 'true';
  $('lockBtn').setAttribute('aria-pressed', String(on));
  send({ type: 'lock', value: on });
};

$('vocalBtn').onclick = () => {
  const on = $('vocalBtn').getAttribute('aria-pressed') !== 'true';
  $('vocalBtn').setAttribute('aria-pressed', String(on));
  $('vocalState').textContent = on ? 'vocals on' : 'instrumental';
  if (!on) $('lyrics').textContent = 'Instrumental. Turn Vocals back on for words.';
  send({ type: 'vocals', value: on });
};

for (const b of document.querySelectorAll('.mode[data-mode]')) {
  b.onclick = () => {
    const mode = b.dataset.mode;
    for (const o of document.querySelectorAll('.mode[data-mode]')) {
      o.setAttribute('aria-pressed', String(o.dataset.mode === mode));
    }
    $('modeHint').textContent = mode === 'musical'
      ? 'sung dialogue: the verse describes this room, right now'
      : 'verse and chorus about the room';
    send({ type: 'mode', value: mode });
  };
}

// The engine switch is not cosmetic: one streams and the other sings.
for (const b of document.querySelectorAll('.mode[data-engine]')) {
  b.onclick = () => {
    const want = b.dataset.engine;
    for (const o of document.querySelectorAll('.mode[data-engine]')) {
      o.setAttribute('aria-pressed', String(o.dataset.engine === want));
    }
    engine = want;
    if (want === 'live') {
      $('vocalState').textContent = 'instrumental';
      $('modeHint').textContent = 'instrumental: the room shapes the next half second';
    } else {
      $('vocalState').textContent = 'vocals on';
      $('modeHint').textContent = 'sung: a movement takes about forty seconds to write';
    }
    send({ type: 'engine', value: want });
  };
}

let textTimer = null;
$('textInput').oninput = (e) => {
  clearTimeout(textTimer);
  const v = e.target.value;
  textTimer = setTimeout(() => send({ type: 'text', value: v }), 250);
};

document.addEventListener('keydown', (e) => {
  if (e.target.tagName === 'INPUT') return;
  if (e.code === 'Space') { e.preventDefault(); $('playBtn').click(); }
});

window.addEventListener('resize', sizeOverlay);
connect();
