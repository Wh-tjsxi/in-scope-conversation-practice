// record.js - the learner's microphone -> a 16 kHz mono 16-bit WAV (what speech recognition takes), the same way in
// Chrome, Safari and Firefox: raw samples straight from Web Audio, resampled and packed here. No MediaRecorder, so
// the browser's own recording format (Safari: mp4/aac, Chrome: webm/opus) never matters and nothing is decoded later.
//
//   recordingUnsupported() -> null | "insecure" | "unsupported"
//   startRecording({onLevel, onTick, maxSeconds}) -> Promise<{stop(), done: Promise<{wav: Blob, seconds, peak}>}>
//       rejects with Error("denied" | "nomic" | "unsupported"); records until stop() or maxSeconds (15).
//       onLevel(0..1) about 12 times a second (the level meter), onTick(seconds so far).
//   resample(samples, fromRate, toRate) -> Float32Array      encodeWav(samples16k) -> Uint8Array   (pure, tested)
export const MAX_SECONDS = 15;
export const RATE = 16000;

export function recordingUnsupported() {
  if (typeof window !== "undefined" && !window.isSecureContext) return "insecure";
  const Ctx = typeof window !== "undefined" && (window.AudioContext || window.webkitAudioContext);
  return Ctx && navigator.mediaDevices?.getUserMedia ? null : "unsupported";
}

// Box-filter then pick: each output sample is the mean of the input samples around it (a simple low-pass, so higher
// frequencies do not fold back into speech); upsampling (a rare 8 kHz mic) interpolates linearly.
export function resample(samples, fromRate, toRate = RATE) {
  if (fromRate === toRate) return Float32Array.from(samples);
  const ratio = fromRate / toRate, n = Math.floor(samples.length / ratio), out = new Float32Array(n);
  if (ratio < 1) {
    for (let i = 0; i < n; i++) {
      const x = i * ratio, a = Math.floor(x), b = Math.min(samples.length - 1, a + 1);
      out[i] = samples[a] + (samples[b] - samples[a]) * (x - a);
    }
    return out;
  }
  for (let i = 0; i < n; i++) {
    const from = Math.floor(i * ratio), to = Math.min(samples.length, Math.max(from + 1, Math.floor((i + 1) * ratio)));
    let sum = 0;
    for (let k = from; k < to; k++) sum += samples[k];
    out[i] = sum / (to - from);
  }
  return out;
}

export function encodeWav(samples, rate = RATE) {
  const bytes = new Uint8Array(44 + samples.length * 2), view = new DataView(bytes.buffer);
  const text = (at, s) => { for (let i = 0; i < s.length; i++) bytes[at + i] = s.charCodeAt(i); };
  text(0, "RIFF"); view.setUint32(4, 36 + samples.length * 2, true); text(8, "WAVE");
  text(12, "fmt "); view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true);
  view.setUint32(24, rate, true); view.setUint32(28, rate * 2, true); view.setUint16(32, 2, true); view.setUint16(34, 16, true);
  text(36, "data"); view.setUint32(40, samples.length * 2, true);
  for (let i = 0; i < samples.length; i++) {
    const s = Math.max(-1, Math.min(1, samples[i]));
    view.setInt16(44 + i * 2, s < 0 ? s * 32768 : s * 32767, true);
  }
  return bytes;
}

export async function startRecording({ onLevel = () => {}, onTick = () => {}, maxSeconds = MAX_SECONDS } = {}) {
  if (recordingUnsupported()) throw new Error("unsupported");
  // Made before the permission prompt, inside the tap: Safari only lets audio run when it starts from a gesture.
  const ctx = new (window.AudioContext || window.webkitAudioContext)();
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true,
                                                                  noiseSuppression: true, autoGainControl: true } });
  } catch (err) {
    ctx.close().catch(() => {});
    const name = err && err.name;
    throw new Error(name === "NotAllowedError" || name === "SecurityError" ? "denied" : "nomic");
  }
  if (ctx.state === "suspended") await ctx.resume().catch(() => {});
  const source = ctx.createMediaStreamSource(stream);
  const node = ctx.createScriptProcessor(4096, 1, 1);   // every current browser runs it, Safari included
  const parts = [];
  let length = 0, peak = 0, finish;
  const limit = Math.ceil(maxSeconds * ctx.sampleRate);
  node.onaudioprocess = (event) => {
    if (length >= limit) return;
    const x = event.inputBuffer.getChannelData(0);
    let sum = 0;
    for (let i = 0; i < x.length; i++) { sum += x[i] * x[i]; peak = Math.max(peak, Math.abs(x[i])); }
    parts.push(x.slice());
    length += x.length;
    onLevel(Math.min(1, Math.sqrt(sum / x.length) * 5));
    onTick(length / ctx.sampleRate);
    if (length >= limit) finish();
  };
  source.connect(node);
  node.connect(ctx.destination);                         // outputs silence; needed for onaudioprocess to fire
  const done = new Promise((resolve) => { finish = resolve; }).then(async () => {
    source.disconnect(); node.disconnect();
    stream.getTracks().forEach((track) => track.stop());  // the browser's mic indicator goes off
    const rate = ctx.sampleRate;
    await ctx.close().catch(() => {});
    const all = new Float32Array(Math.min(length, limit));
    let at = 0;
    for (const part of parts) {
      const take = Math.min(part.length, all.length - at);
      all.set(part.subarray(0, take), at);
      at += take;
    }
    const samples = resample(all, rate).subarray(0, maxSeconds * RATE);
    return { wav: new Blob([encodeWav(samples)], { type: "audio/wav" }), seconds: samples.length / RATE, peak };
  });
  return { stop: () => finish(), done };
}
