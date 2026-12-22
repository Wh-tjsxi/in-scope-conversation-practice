// photo.js - the lesson reader for photos: text recognition (OCR) with Tesseract.js 7.0.0 (Apache-2.0), its engine and
// the one language model needed ("eng" ~3.0 MB, "chi_sim" ~1.7 MB, gzipped) from pinned versions on the jsDelivr CDN,
// downloaded the first time a learner picks a photo, then kept for the next photo.
const TESSERACT = "https://cdn.jsdelivr.net/npm/tesseract.js@7.0.0/dist/tesseract.esm.min.js";
const MODELS = (lang) => `https://cdn.jsdelivr.net/npm/@tesseract.js-data/${lang}@1.0.0/4.0.0_best_int`;
let ocr = null;          // {lang, worker, onStatus}

export async function read(file, {ocrLanguage = "eng", onStatus} = {}) {
  if (!ocr || ocr.lang !== ocrLanguage) {
    if (ocr) await ocr.worker.terminate();
    const {createWorker} = (await import(TESSERACT)).default;
    const state = {lang: ocrLanguage, onStatus};
    state.worker = await createWorker(ocrLanguage, 1, {langPath: MODELS(ocrLanguage), logger: (m) => {
      const pct = Math.round(100 * (m.progress || 0));
      if (m.status === "recognizing text") state.onStatus?.({stage: "reading", pct});
      else if (/load/.test(m.status || "")) state.onStatus?.({stage: "loading", pct});
    }});
    ocr = state;
  }
  ocr.onStatus = onStatus;
  const {data} = await ocr.worker.recognize(file);
  // Chinese comes back with spaces between characters; joined again, the server can split it into words.
  return ocrLanguage === "chi_sim" ? data.text.replace(/([\u3400-\u9fff])[ \t]+(?=[\u3400-\u9fff])/g, "$1") : data.text;
}
