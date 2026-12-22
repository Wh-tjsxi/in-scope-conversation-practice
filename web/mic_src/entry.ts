/**
 * entry.ts - the learner's on-device microphone for web/static/index.html: speech becomes text INSIDE the browser
 * with an open speech model (Whisper via Transformers.js), so no audio leaves the learner's device.
 *
 * REBUILD (from the repo root; needs Node, downloads the pinned esbuild 0.24.2 and @huggingface/transformers 4.3.2 once):
 *   cd web/mic_src && npm install && npx esbuild entry.ts --bundle --format=esm --minify --target=es2020 --outfile=../static/mic/mic.js && npx esbuild worker.ts --bundle --format=esm --minify --target=es2020 --outfile=../static/mic/mic-worker.js
 *
 * WHAT
 *   micUnsupported() -> null | "insecure" | "unsupported"   checked before showing the mic as usable
 *   createMic(onStatus, options?) -> Mic
 *   Mic.listen(language) -> Promise<string>   records (tap again = mic.stop(), or MAX_SECONDS), then transcribes;
 *       "" when nothing was heard. Rejects with Error(code), code "denied" | "nomic" | "load" | "run" | "busy".
 *   Mic.stop()          ends the recording early (the transcript still comes from listen()).
 *   Mic.load()          downloads/starts the model now; listen() calls it itself on first use.
 *   Mic.transcribe(audio16k, language) -> {text, ms}   for tests: transcribe samples without the microphone.
 *   to16k(AudioBuffer) -> Float32Array   mono 16 kHz, what Whisper wants.
 *   onStatus gets {kind:"loading", loaded, total} (bytes, first time only) | {kind:"recording", seconds}
 *       | {kind:"transcribing"} | {kind:"idle"}.
 *
 * HOW
 *   The model runs in a Web Worker (mic-worker.js): WebGPU when the browser gives an adapter, else WebAssembly.
 *   It is only downloaded when the learner first taps the mic, from the Hugging Face CDN (the runtime's .wasm from
 *   cdn.jsdelivr.net), and kept in the browser Cache afterwards. Only model files are downloaded; audio is never sent.
 *   Capture: getUserMedia at the device's own rate, resampled to 16 kHz mono with OfflineAudioContext at the end.
 */

// Chosen by measurement (see the proofs/mic notes): 16-bit weights on a GPU with 16-bit support, else 8-bit on the CPU.
export const PLANS = [
  { device: "webgpu", needs: "shader-f16", model: "onnx-community/whisper-base",
    dtype: { encoder_model: "fp16", decoder_model_merged: "fp16" } },
  { device: "wasm", model: "onnx-community/whisper-base", dtype: { encoder_model: "q8", decoder_model_merged: "q8" } },
];
export const MAX_SECONDS = 15;
const SILENCE_PEAK = 0.01;       // a recording whose loudest sample is below this is treated as "nothing heard"

export type MicStatus =
  | { kind: "loading"; loaded: number; total: number }
  | { kind: "recording"; seconds: number }
  | { kind: "transcribing" }
  | { kind: "idle" };

export function micUnsupported(): null | "insecure" | "unsupported" {
  if (typeof window !== "undefined" && !window.isSecureContext) return "insecure";
  const ok = typeof Worker !== "undefined" && typeof WebAssembly !== "undefined"
    && typeof AudioContext !== "undefined" && typeof OfflineAudioContext !== "undefined"
    && !!navigator.mediaDevices?.getUserMedia;
  return ok ? null : "unsupported";
}

export async function to16k(buf: AudioBuffer): Promise<Float32Array> {
  let mono = buf.getChannelData(0);
  if (buf.numberOfChannels > 1) {
    mono = new Float32Array(buf.length);
    for (let c = 0; c < buf.numberOfChannels; c++) {
      const ch = buf.getChannelData(c);
      for (let i = 0; i < ch.length; i++) mono[i] += ch[i] / buf.numberOfChannels;
    }
  }
  if (buf.sampleRate === 16000) return mono.slice();
  const off = new OfflineAudioContext(1, Math.max(1, Math.ceil(buf.length * 16000 / buf.sampleRate)), 16000);
  const src = off.createBufferSource();
  const one = off.createBuffer(1, buf.length, buf.sampleRate);
  one.copyToChannel(mono, 0);
  src.buffer = one;
  src.connect(off.destination);
  src.start();
  return (await off.startRendering()).getChannelData(0).slice();
}

export interface MicOptions { device?: "webgpu" | "wasm"; model?: string; dtype?: unknown }   // tests: one fixed plan

export function createMic(onStatus: (s: MicStatus) => void, opt: MicOptions = {}) {
  let worker: Worker | null = null;
  let loading: Promise<{ device: string; model: string; ms: number }> | null = null;
  let nextId = 1;
  const waiting = new Map<number, { ok: (v: { text: string; ms: number }) => void; fail: (e: Error) => void }>();
  let stopNow: (() => void) | null = null;
  let busy = false;

  function load() {
    if (loading) return loading;
    loading = new Promise((ok, fail) => {
      worker = new Worker(new URL("./mic-worker.js", import.meta.url), { type: "module" });
      worker.onmessage = (e) => {
        const m = e.data;
        if (m.type === "progress") onStatus({ kind: "loading", loaded: m.loaded, total: m.total });
        else if (m.type === "ready") ok({ device: m.device, model: m.model, ms: m.ms });
        else if (m.type === "text") { waiting.get(m.id)?.ok({ text: m.text, ms: m.ms }); waiting.delete(m.id); }
        else if (m.type === "error" && m.stage === "load") fail(Object.assign(new Error("load"), { detail: m.message }));
        else if (m.type === "error") { waiting.get(m.id)?.fail(Object.assign(new Error("run"), { detail: m.message })); waiting.delete(m.id); }
      };
      worker.onerror = (e) => fail(Object.assign(new Error("load"), { detail: e.message }));
      const plans = opt.device ? [{ device: opt.device, model: opt.model, dtype: opt.dtype }] : PLANS;
      worker.postMessage({ type: "load", plans });
    });
    loading.catch(() => { worker?.terminate(); worker = null; loading = null; });   // a later tap may try again
    return loading;
  }

  async function transcribe(audio: Float32Array, language: string) {
    await load();
    return new Promise<{ text: string; ms: number }>((ok, fail) => {
      const id = nextId++;
      waiting.set(id, { ok, fail });
      worker!.postMessage({ type: "run", id, audio, language });
    });
  }

  async function openMic(): Promise<MediaStream> {
    try {
      return await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true } });
    } catch (err) {
      const name = (err as DOMException)?.name;
      throw new Error(name === "NotAllowedError" || name === "SecurityError" ? "denied" : "nomic");
    }
  }

  async function record(stream: MediaStream): Promise<AudioBuffer> {
    const ctx = new AudioContext();
    const src = ctx.createMediaStreamSource(stream);
    const node = ctx.createScriptProcessor(4096, 1, 1);   // simplest capture that every current browser runs
    const parts: Float32Array[] = [];
    let n = 0;
    node.onaudioprocess = (e) => { const x = e.inputBuffer.getChannelData(0); parts.push(x.slice()); n += x.length; };
    src.connect(node);
    node.connect(ctx.destination);                       // outputs silence; needed for onaudioprocess to fire
    const t0 = performance.now();
    onStatus({ kind: "recording", seconds: 0 });
    await new Promise<void>((done) => {
      const tick = setInterval(() => {
        const s = (performance.now() - t0) / 1000;
        if (s >= MAX_SECONDS) finish(); else onStatus({ kind: "recording", seconds: s });
      }, 250);
      function finish() { clearInterval(tick); stopNow = null; done(); }
      stopNow = finish;
    });
    src.disconnect(); node.disconnect();
    stream.getTracks().forEach((t) => t.stop());          // the browser's mic indicator goes off
    const out = ctx.createBuffer(1, Math.max(1, n), ctx.sampleRate);
    let at = 0;
    for (const p of parts) { out.copyToChannel(p, 0, at); at += p.length; }
    await ctx.close();
    return out;
  }

  async function listen(language: string): Promise<string> {
    if (busy) throw new Error("busy");
    busy = true;
    try {
      const stream = await openMic();                    // no microphone: no model download either
      const loaded = load();                             // download in parallel with the learner speaking
      loaded.catch(() => {});
      const audio = await to16k(await record(stream));
      let peak = 0;
      for (let i = 0; i < audio.length; i++) peak = Math.max(peak, Math.abs(audio[i]));
      if (audio.length < 16000 * 0.3 || peak < SILENCE_PEAK) return "";
      onStatus({ kind: "transcribing" });
      try { await loaded; } catch { throw new Error("load"); }
      return (await transcribe(audio, language)).text;
    } finally {
      busy = false;
      onStatus({ kind: "idle" });
    }
  }

  return {
    listen,
    stop: () => stopNow?.(),
    load,
    transcribe,
    get recording() { return !!stopNow; },
  };
}
