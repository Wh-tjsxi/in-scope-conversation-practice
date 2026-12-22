/**
 * worker.ts - runs the open speech model (Whisper, ONNX, via Transformers.js) in a Web Worker so the page never
 * freezes. Bundled into web/static/mic/mic-worker.js; entry.ts starts it. See entry.ts for the rebuild command.
 *
 * Messages in:  {type:"load", plans: [{device: "webgpu" | "wasm", model, dtype, needs?}]}   first plan that loads wins
 *               {type:"run", id, audio: Float32Array (16 kHz mono), language: "english" | "chinese"}
 * Messages out: {type:"progress", loaded, total}       bytes of model files downloaded so far (first load only)
 *               {type:"ready", device, model, ms}
 *               {type:"text", id, text, ms}
 *               {type:"error", id?, stage: "load" | "run", message}
 */
import { env, pipeline } from "@huggingface/transformers";
import { Converter } from "opencc-js/t2cn";

env.allowLocalModels = false;     // weights come from the Hugging Face CDN and are kept in the browser Cache
const toSimplified = Converter({ from: "t", to: "cn" });   // Whisper often writes Mandarin in traditional characters

type Asr = (audio: Float32Array, opts: object) => Promise<{ text: string } | { text: string }[]>;
let asr: Asr | null = null;

async function gpuAdapter(): Promise<any> {
  try {
    return (await (navigator as any).gpu?.requestAdapter()) || null;
  } catch {
    return null;
  }
}

async function load(model: string, dtype: unknown, device: string): Promise<Asr> {
  const p = await pipeline("automatic-speech-recognition", model, {
    device: device as any,
    dtype: dtype as any,
    progress_callback: (p: any) => {
      if (p.status === "progress_total") postMessage({ type: "progress", loaded: p.loaded, total: p.total });
    },
  });
  const f = p as unknown as Asr;
  await f(new Float32Array(16000), { language: "english", task: "transcribe" });   // warm-up: compiles kernels now
  return f;
}

self.onmessage = async (e: MessageEvent) => {
  const m = e.data;
  if (m.type === "load") {
    // m.plans: [{device, model, dtype, needs?: "shader-f16"}], tried in order; the first that loads is used
    const t0 = performance.now();
    const adapter = await gpuAdapter();
    let last: unknown = new Error("no plan fits this browser");
    for (const p of m.plans) {
      if (p.device === "webgpu" && (!adapter || (p.needs && !adapter.features.has(p.needs)))) continue;
      try {
        asr = await load(p.model, p.dtype, p.device);
        postMessage({ type: "ready", device: p.device, model: p.model, ms: performance.now() - t0 });
        return;
      } catch (err) {
        last = err;                                       // e.g. a WebGPU adapter the model will not run on
      }
    }
    postMessage({ type: "error", stage: "load", message: String((last as Error)?.message || last) });
  } else if (m.type === "run") {
    const t0 = performance.now();
    try {
      if (!asr) throw new Error("model not loaded");
      const out = await asr(m.audio, { language: m.language, task: "transcribe" });
      let text = (Array.isArray(out) ? out[0] : out).text.trim();
      if (m.language === "chinese") text = toSimplified(text);
      postMessage({ type: "text", id: m.id, text, ms: performance.now() - t0 });
    } catch (err) {
      postMessage({ type: "error", id: m.id, stage: "run", message: String((err as Error)?.message || err) });
    }
  }
};
