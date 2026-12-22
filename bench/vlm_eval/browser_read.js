"use strict";
// browser_read.js - the app's OWN in-browser lesson readers (web/static/lesson/photo.js: Tesseract.js 7.0.0; pdf.js:
// pdfjs-dist 6.5.438), imported unchanged into headless Chrome, run on every test file. Also renders each PDF's first
// page to PNG with pdf.js (scale 2): the picture a VLM would be sent for a PDF.
//   PW_CORE=<.../playwright-core> node bench/vlm_eval/browser_read.js
// Out: bench/results/vlm-browser-<stamp>.json  {reader: {id: {text, ms}}} and bench/vlm_eval/files/<id>.page.png
// Sound: --mute-audio plus e2e/run.js's SILENCE script (nothing here makes sound; belt and braces).
const fs = require("fs");
const http = require("http");
const path = require("path");
const { chromium } = require(process.env.PW_CORE || "playwright-core");

const ROOT = path.resolve(__dirname, "..", "..");
const STATIC = path.join(ROOT, "web", "static");
const FILES = path.join(__dirname, "files");
const OUT = path.join(ROOT, "bench", "results");
const CHROME = process.env.CHROME || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const STAMP = new Date().toISOString().replace(/[-:]/g, "").slice(0, 15).replace("T", "-");
const OCR = { en: "eng", zh: "chi_sim" };                 // as web/static/index.html PAIRS[...].ocr
const set = JSON.parse(fs.readFileSync(path.join(__dirname, "testset.json"), "utf8"));
const manifest = JSON.parse(fs.readFileSync(path.join(FILES, "manifest.json"), "utf8"));

const SILENCE = `(() => {
  const fake = { speaking: false, pending: false, paused: false, speak(u) { setTimeout(() => u.onend && u.onend(), 10); },
    cancel() {}, pause() {}, resume() {}, getVoices() { return []; }, addEventListener() {}, removeEventListener() {} };
  Object.defineProperty(window, "speechSynthesis", { value: fake, configurable: true });
  const connect = AudioNode.prototype.connect;
  AudioNode.prototype.connect = function (target, ...rest) {
    if (target instanceof AudioDestinationNode) { const g = this.context.createGain(); g.gain.value = 0; connect.call(g, target);
      return connect.call(this, g, ...rest), target; }
    return connect.call(this, target, ...rest);
  };
  const play = HTMLMediaElement.prototype.play;
  HTMLMediaElement.prototype.play = function () { this.muted = true; this.volume = 0; return play.call(this); };
})();`;

const TYPES = { ".js": "text/javascript", ".html": "text/html", ".png": "image/png", ".jpg": "image/jpeg", ".pdf": "application/pdf" };
function serve() {     // read-only: web/static at /, the test files at /files/
  const server = http.createServer((req, res) => {
    const url = decodeURIComponent(req.url.split("?")[0]);
    if (url === "/blank.html") { res.writeHead(200, { "Content-Type": "text/html" }); return res.end("<!doctype html><title>eval</title>"); }
    const file = url.startsWith("/files/") ? path.join(FILES, url.slice(7)) : path.join(STATIC, url);
    if (!file.startsWith(FILES) && !file.startsWith(STATIC)) { res.writeHead(403); return res.end(); }
    fs.readFile(file, (err, data) => {
      if (err) { res.writeHead(404); return res.end(); }
      res.writeHead(200, { "Content-Type": TYPES[path.extname(file)] || "application/octet-stream" }); res.end(data);
    });
  });
  return new Promise((ok) => server.listen(0, "127.0.0.1", () => ok(server)));
}

(async () => {
  const server = await serve();
  const base = `http://127.0.0.1:${server.address().port}`;
  const browser = await chromium.launch({ executablePath: CHROME, headless: true, args: ["--mute-audio"] });
  const page = await browser.newPage();
  await page.addInitScript(SILENCE);
  page.on("console", (m) => { if (m.type() === "error") console.log("[page]", m.text()); });
  await page.goto(`${base}/blank.html`);

  const result = { made: new Date().toISOString(), machine: `${process.platform} ${process.arch}`, chrome: browser.version(),
                   readers: { tesseract: {}, pdfjs: {}, "tesseract-on-pdf-render": {} }, first_load_ms: {} };
  // Run in the page: one reader on one file. Returns {text, ms}.
  const run = (mod, file, opts) => page.evaluate(async ([mod, file, opts]) => {
    const { read } = await import(`/lesson/${mod}.js`);
    const blob = await (await fetch(`/files/${file}`)).blob();
    const t = performance.now();
    const text = await read(blob, opts);
    return { text, ms: Math.round(performance.now() - t) };
  }, [mod, file, opts]);

  // First use per language downloads Tesseract's engine + model (not counted in the per-file times below).
  for (const lang of ["en", "zh"]) {
    const first = set.items.find((i) => i.lang === lang && i.kind === "image");
    const r = await run("photo", manifest.items[first.id].file, { ocrLanguage: OCR[lang] });
    result.first_load_ms[OCR[lang]] = r.ms;
    // photo.js keeps one worker for one language: group by language so each per-file time is warm
    for (const item of set.items.filter((i) => i.lang === lang && i.kind === "image")) {
      result.readers.tesseract[item.id] = await run("photo", manifest.items[item.id].file, { ocrLanguage: OCR[lang] });
      console.log("tesseract", item.id, result.readers.tesseract[item.id].ms, "ms");
    }
  }
  for (const item of set.items.filter((i) => i.kind === "pdf")) {
    const file = manifest.items[item.id].file;
    result.readers.pdfjs[item.id] = await run("pdf", file, {});
    console.log("pdfjs", item.id, result.readers.pdfjs[item.id].ms, "ms", JSON.stringify(result.readers.pdfjs[item.id].text.slice(0, 40)));
    // page 1 -> PNG with the same pdf.js the app loads
    const dataUrl = await page.evaluate(async (file) => {
      const pdfjs = await import("https://cdn.jsdelivr.net/npm/pdfjs-dist@6.5.438/build/pdf.min.mjs");
      pdfjs.GlobalWorkerOptions.workerSrc = "https://cdn.jsdelivr.net/npm/pdfjs-dist@6.5.438/build/pdf.worker.min.mjs";
      const doc = await pdfjs.getDocument({ data: new Uint8Array(await (await fetch(`/files/${file}`)).arrayBuffer()),
        cMapUrl: "https://cdn.jsdelivr.net/npm/pdfjs-dist@6.5.438/cmaps/", cMapPacked: true,
        standardFontDataUrl: "https://cdn.jsdelivr.net/npm/pdfjs-dist@6.5.438/standard_fonts/" }).promise;
      const p = await doc.getPage(1);
      const vp = p.getViewport({ scale: 2 });
      const canvas = document.createElement("canvas"); canvas.width = vp.width; canvas.height = vp.height;
      await p.render({ canvasContext: canvas.getContext("2d"), viewport: vp, canvas }).promise;
      return canvas.toDataURL("image/png");
    }, file);
    const png = `${item.id}.page.png`;
    fs.writeFileSync(path.join(FILES, png), Buffer.from(dataUrl.split(",")[1], "base64"));
    manifest.items[item.id].page_png = png;
  }
  // Extra (not in the app today): Tesseract on the rendered PDF page, i.e. a browser-only fallback for scanned PDFs.
  for (const lang of ["en", "zh"]) {
    for (const item of set.items.filter((i) => i.lang === lang && i.kind === "pdf")) {
      result.readers["tesseract-on-pdf-render"][item.id] = await run("photo", manifest.items[item.id].page_png, { ocrLanguage: OCR[lang] });
    }
  }
  fs.writeFileSync(path.join(FILES, "manifest.json"), JSON.stringify(manifest, null, 2));
  fs.mkdirSync(OUT, { recursive: true });
  const out = path.join(OUT, `vlm-browser-${STAMP}.json`);
  fs.writeFileSync(out, JSON.stringify(result, null, 2));
  console.log("wrote", out, "first loads", JSON.stringify(result.first_load_ms));
  await browser.close(); server.close();
})().catch((e) => { console.error(e); process.exit(1); });
