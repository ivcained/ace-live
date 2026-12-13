/* Musical Moment: one photo, one song.
 *
 * The photo is read here, on the phone. Nothing but six numbers, a name and a
 * list of recent casts goes to the server. That is the whole privacy story and
 * it is true: there is no image upload anywhere in this file.
 */
(() => {
  'use strict';

  const API = window.MUSICAL_API || '';   // '' = same origin
  const $ = (id) => document.getElementById(id);

  const state = {
    sdk: null,
    user: null,
    stream: null,
    frames: [],
    job: null,
    audio: null,
    startedAt: 0,
  };

  // ---------------------------------------------------------------- host sdk
  async function boot() {
    const sdk = window.miniapp && window.miniapp.sdk;
    if (!sdk) return;                       // plain browser: still works
    state.sdk = sdk;
    try { await sdk.actions.ready(); } catch (e) {}
    try {
      const ctx = await Promise.race([
        sdk.context,
        new Promise((_, rej) => setTimeout(rej, 2500)),
      ]);
      if (ctx && ctx.user) state.user = ctx.user;
    } catch (e) { /* no host context */ }
    if (state.user) {
      $('status').textContent = `Making this for @${state.user.username}.`;
    }
  }

  // -------------------------------------------------------------- the camera
  async function startCamera() {
    state.stream = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: 'user', width: { ideal: 720 }, height: { ideal: 960 } },
      audio: false,
    });
    const v = $('video');
    v.srcObject = state.stream;
    await v.play();
    v.classList.remove('hidden');
    $('idle').classList.add('hidden');
  }

  function stopCamera() {
    if (state.stream) {
      for (const t of state.stream.getTracks()) t.stop();
      state.stream = null;
    }
    $('video').classList.add('hidden');
  }

  /* Read the frame: mean light, colour warmth, and how much it moves.
     Cheap, local, and enough to describe a room. */
  function readFrame(video) {
    const c = document.createElement('canvas');
    const w = 96, h = 128;
    c.width = w; c.height = h;
    const g = c.getContext('2d', { willReadFrequently: true });
    g.drawImage(video, 0, 0, w, h);
    const d = g.getImageData(0, 0, w, h).data;
    let lum = 0, warm = 0, n = 0;
    const grid = new Float32Array(w * h);
    for (let i = 0, p = 0; i < d.length; i += 4, p++) {
      const r = d[i], gg = d[i + 1], b = d[i + 2];
      const l = (0.2126 * r + 0.7152 * gg + 0.0722 * b) / 255;
      lum += l; warm += (r - b) / 255; n++;
      grid[p] = l;
    }
    return { lum: lum / n, warm: warm / n, grid };
  }

  function motionBetween(a, b) {
    let sum = 0;
    for (let i = 0; i < a.length; i++) sum += Math.abs(a[i] - b[i]);
    return Math.min(1, (sum / a.length) * 6);
  }

  async function sample() {
    const v = $('video');
    const frames = [];
    for (let i = 0; i < 3; i++) {
      frames.push(readFrame(v));
      await new Promise((r) => setTimeout(r, 220));
    }
    const light = frames.reduce((s, f) => s + f.lum, 0) / frames.length;
    const warm = frames.reduce((s, f) => s + f.warm, 0) / frames.length;
    const motion = (motionBetween(frames[0].grid, frames[1].grid) +
                    motionBetween(frames[1].grid, frames[2].grid)) / 2;

    // draw the still the person sees, so the moment is on screen while it renders
    const still = $('still');
    const g = still.getContext('2d');
    const vw = v.videoWidth || 480, vh = v.videoHeight || 640;
    const s = Math.min(still.width / vw, still.height / vh);
    g.drawImage(v, (still.width - vw * s) / 2, (still.height - vh * s) / 2, vw * s, vh * s);
    still.classList.remove('hidden');

    return {
      // brightness maps straight onto the app's "dark room / bright room" axis
      brightness: clamp(light * 1.35),
      // red minus blue, rescaled: candlelight positive, fluorescent negative
      warmth: clamp(0.5 + warm * 2.2),
      motion: clamp(motion),
      presence: 0.9,                  // they just took a selfie
      // mood is not readable from pixels without a face model, so it comes from
      // what they have been posting; neutral until the history arrives
      valence: 0.1,
      arousal: clamp(0.3 + motion * 0.6),
    };
  }

  const clamp = (x) => Math.max(0, Math.min(1, x));

  // ------------------------------------------------------------------ server
  async function history() {
    if (!state.user) return [];
    try {
      const r = await fetch(`${API}/api/casts?fid=${state.user.fid}`);
      if (!r.ok) return [];
      const d = await r.json();
      return d.casts || [];
    } catch (e) { return []; }
  }

  async function startJob(features) {
    const casts = await history();
    const r = await fetch(`${API}/api/musical`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({
        name: state.user ? state.user.username : '',
        features,
        history: casts,
      }),
    });
    if (r.status === 402) {
      const d = await r.json();
      throw new Error(`Payment needed: ${d.price_usd} USDC to ${d.pay_to}`);
    }
    if (!r.ok) throw new Error(`server said ${r.status}`);
    return r.json();
  }

  async function poll(id) {
    for (let i = 0; i < 150; i++) {
      const r = await fetch(`${API}/api/musical/${id}`);
      const d = await r.json();
      $('step').textContent = `step 2 / 3 · ${d.status}`;
      if (d.libretto) showLibretto(d.libretto);
      if (d.status === 'done') return d;
      if (d.status === 'failed') throw new Error(d.error || 'render failed');
      await new Promise((res) => setTimeout(res, 2500));
    }
    throw new Error('timed out');
  }

  // --------------------------------------------------------------------- ui
  function showLibretto(text) {
    const el = $('libretto');
    el.textContent = '';
    for (const line of text.split('\n')) {
      if (/^\[.+\]$/.test(line.trim())) {
        const t = document.createElement('div');
        t.className = 'tag';
        t.textContent = line.trim();
        el.append(t);
      } else {
        el.append(document.createTextNode(line + '\n'));
      }
    }
    $('sheet').classList.remove('hidden');
  }

  async function run() {
    const go = $('go');
    go.disabled = true;
    $('status').className = 'status';
    $('status').textContent = 'Opening the camera…';
    try {
      if (!state.stream) await startCamera();
      $('step').textContent = 'step 1 / 3 · reading the room';
      const features = await sample();
      stopCamera();
      $('status').textContent = 'Writing the scene…';
      state.startedAt = Date.now();
      const job = await startJob(features);
      state.job = job.id;
      const done = await poll(job.id);
      state.audio = done.audio;
      $('audio').src = done.audio;
      $('elapsed').textContent = `${Math.round((Date.now() - state.startedAt) / 1000)}s`;
      $('status').textContent = 'Done. Listen, then post it.';
      $('step').textContent = 'step 3 / 3 · complete';
      // the song is the subject now: shrink the photo, promote the post action
      $('stage').classList.add('done');
      document.body.classList.add('done');
      $('post').classList.remove('hidden');
      $('post').classList.remove('ghost');
      $('post').classList.add('primary');
      go.classList.add('ghost');
      go.classList.remove('primary');
      go.textContent = 'Make another';
      $('sheet').scrollIntoView({ behavior: 'smooth', block: 'start' });
    } catch (e) {
      $('status').className = 'status err';
      $('status').textContent = e.message;
      $('step').textContent = 'stopped';
      go.disabled = false;
      return;
    }
    go.disabled = false;
    if (go.textContent !== 'Make another') go.textContent = 'Make another';
  }

  async function post() {
    const url = new URL(state.audio, location.origin).href;
    const text = 'My room, as a musical number.';
    if (!state.sdk) {
      $('status').textContent = 'Open this inside Farcaster to post it.';
      return;
    }
    try {
      await state.sdk.actions.composeCast({ text, embeds: [url] });
    } catch (e) {
      $('status').className = 'status err';
      $('status').textContent = `Could not open the composer: ${e.message}`;
    }
  }

  $('go').addEventListener('click', run);
  $('post').addEventListener('click', post);
  // a handle for testing the flow without a camera in front of it
  window.__mm = { state, run, startJob, poll, showLibretto, sample };
  boot();
})();
