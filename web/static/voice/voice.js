// voice.js - plays the partner's line in the open-model voice: raw PCM (s16le, mono) scheduled chunk after chunk with
// Web Audio, starting once a little audio is buffered. The PCM comes from POST /api/speak (say) or from a spoken turn's
// answer, which carries it after its JSON lines (play; /speak/turn.js).
//
//   SceneVoice.say(text, "en" | "zh", {onStart, onEnd}) -> Promise<{ok: true} | {ok: false, why}>
//     ok:    onStart() ran when the sound started, onEnd() runs when it stops.
//     not ok ("refused" 429/404, "error", "slow" = no audio within FIRST_AUDIO_MS, "noaudio", "warming", "stopped"):
//            nothing was played; the caller speaks the line another way. On "slow" the request keeps going in the
//            background (it is the warm-up: the voice GPU sleeps when idle and takes minutes to wake) and its audio
//            is dropped; until it finishes, later lines answer "warming" at once instead of waiting again, but for at
//            most WARMING_MAX_MS: one hung request never forces the browser's voice for the rest of the visit.
//   SceneVoice.play(reader, rate, {onStart, onEnd}) -> Promise<{ok: true} | {ok: false, why}>   reader: anything with
//            read() -> {done, value: Uint8Array} (a stream's reader), already carrying audio.
//   SceneVoice.stop()  silences the current line.
//   SceneVoice.utterance()  a stand-in for a SpeechSynthesisUtterance whose "start"/"end" follow the real audio, for
//            the face (PartnerFace.speak(text, utterance) opens the mouth on "start" and closes it on "end").
"use strict";
(() => {
  const FIRST_AUDIO_MS = 1500;
  const WARMING_MAX_MS = 30000;
  const START_BUFFER_S = 0.25;     // audio buffered before playback starts: rides over the gap after the first tiny chunk
  const LEAD_S = 0.03;
  let ctx = null, line = 0, sources = [], warmingSince = 0;

  function audio() {
    if (ctx) return ctx;
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx) return null;
    ctx = new Ctx();
    return ctx;
  }
  // Browsers start audio only after a tap or key press: unlock on the first one.
  function unlock() {
    const c = audio();
    if (c && c.state === "suspended") c.resume().catch(() => {});
    if (c) {
      const b = c.createBuffer(1, 1, 22050), s = c.createBufferSource();     // a silent sample (iOS Safari needs one)
      s.buffer = b; s.connect(c.destination); s.start();
    }
  }
  for (const kind of ["pointerdown", "keydown", "touchend"]) addEventListener(kind, unlock, {capture: true, once: true});

  function stop() {
    line++;
    for (const s of sources) { try { s.stop(); } catch (e) { /* already stopped */ } }
    sources = [];
  }

  function utterance() {
    const u = new EventTarget();
    u.rate = 1;
    return u;
  }

  async function drain(reader) {
    try { while (!(await reader.read()).done) { /* dropped */ } } catch (e) { /* gone */ }
  }

  const warming = () => warmingSince > 0 && Date.now() - warmingSince < WARMING_MAX_MS;

  async function say(text, language, hooks = {}) {
    stop();
    const id = line;
    const c = audio();
    if (!c) return {ok: false, why: "noaudio"};
    if (warming()) return {ok: false, why: "warming"};
    if (c.state === "suspended") c.resume().catch(() => {});
    let answer;
    const timer = {};
    const first = new Promise((resolve) => { timer.id = setTimeout(() => resolve("slow"), FIRST_AUDIO_MS); });
    const request = fetch("/api/speak", {method: "POST", headers: {"Content-Type": "application/json"},
                                         body: JSON.stringify({text, language})});
    const startWarmup = (reader) => {
      const since = warmingSince = Date.now();
      (reader ? drain(reader) : request.then((a) => a.body && drain(a.body.getReader())).catch(() => {}))
        .finally(() => { if (warmingSince === since) warmingSince = 0; });
    };
    try {
      answer = await Promise.race([request, first]);
    } catch (e) {
      clearTimeout(timer.id);
      return {ok: false, why: "error"};
    }
    if (answer === "slow") { startWarmup(null); return {ok: false, why: "slow"}; }
    if (!answer.ok || !answer.body) {
      clearTimeout(timer.id);
      return {ok: false, why: answer.status === 429 || answer.status === 404 ? "refused" : "error"};
    }
    const rate = Number(answer.headers.get("x-audio-sample-rate")) || 24000;
    const reader = answer.body.getReader();
    // The first bytes must come within FIRST_AUDIO_MS of the request (the same timer as the headers).
    let chunk;
    try {
      chunk = await Promise.race([reader.read(), first]);
    } catch (e) {
      clearTimeout(timer.id);
      return {ok: false, why: "error"};
    }
    clearTimeout(timer.id);
    if (chunk === "slow") { startWarmup(reader); return {ok: false, why: "slow"}; }
    return stream(c, reader, rate, chunk, id, hooks);
  }

  // A spoken turn's audio: already coming (the server waited for its first bytes), so no time limit here.
  async function play(reader, rate, hooks = {}) {
    stop();
    const id = line;
    const c = audio();
    if (!c) { drain(reader); return {ok: false, why: "noaudio"}; }
    if (c.state === "suspended") c.resume().catch(() => {});
    let chunk;
    try { chunk = await reader.read(); } catch (e) { return {ok: false, why: "error"}; }
    return stream(c, reader, rate || 24000, chunk, id, hooks);
  }

  function stream(c, reader, rate, chunk, id, hooks) {
    if (id !== line) { drain(reader); return {ok: false, why: "stopped"}; }
    if (chunk.done) return {ok: false, why: "error"};          // an empty answer
    let carry = null, pending = [], buffered = 0, next = 0, started = false, done = false, ended = false;

    function schedule(samples) {
      const buffer = c.createBuffer(1, samples.length, rate);
      buffer.copyToChannel(samples, 0);
      const s = c.createBufferSource();
      s.buffer = buffer; s.connect(c.destination);
      next = Math.max(next, c.currentTime + LEAD_S);
      s.start(next);
      next += buffer.duration;
      sources.push(s);
      s.onended = () => {
        sources = sources.filter((x) => x !== s);
        if (done && id === line && sources.length === 0 && !ended) { ended = true; hooks.onEnd && hooks.onEnd(); }
      };
    }
    function begin() {
      started = true;
      next = c.currentTime + LEAD_S;
      for (const p of pending) schedule(p);
      pending = [];
      setTimeout(() => { if (id === line && hooks.onStart) hooks.onStart(); }, LEAD_S * 1000);
    }

    // Audio is coming: the rest is read in the background and the caller goes on.
    (async () => {
      for (;;) {
        if (chunk.done) break;
        let bytes = chunk.value;
        if (carry) { const b = new Uint8Array(carry.length + bytes.length); b.set(carry); b.set(bytes, carry.length); bytes = b; carry = null; }
        if (bytes.length % 2) { carry = bytes.slice(-1); bytes = bytes.slice(0, -1); }
        if (bytes.length) {
          const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.length);
          const samples = new Float32Array(bytes.length / 2);
          for (let i = 0; i < samples.length; i++) samples[i] = view.getInt16(i * 2, true) / 32768;
          if (started) schedule(samples);
          else { pending.push(samples); buffered += samples.length / rate; if (buffered >= START_BUFFER_S) begin(); }
        }
        try { chunk = await reader.read(); } catch (e) { break; }
        if (id !== line) { drain(reader); return; }
      }
      done = true;
      if (!started && pending.length) begin();
      if (sources.length === 0 && !ended && id === line) { ended = true; hooks.onEnd && hooks.onEnd(); }
    })();
    return {ok: true};
  }

  window.SceneVoice = {say, play, stop, utterance, unlock};
})();
