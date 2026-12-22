// pdf.js - the lesson reader for PDFs: the PDF's own text layer with pdf.js (Mozilla, Apache-2.0), a pinned version
// from the jsDelivr CDN, downloaded the first time a learner picks a PDF. A scanned PDF (pictures only) has no text
// layer: its pages are drawn as pictures and read by the photo reader (photo.js) instead - in the 2026-12-22 test
// (proofs/syllabus/vlm-vs-browser.md) that read both scanned pages exactly, where the text layer gave nothing.
const PDFJS = "https://cdn.jsdelivr.net/npm/pdfjs-dist@6.5.438";
const MAX_CHARACTERS = 20000;            // what the server takes; later pages are not read
const MAX_SCANNED_PAGES = 5;             // photo reading takes ~0.2-2 s a page; a lesson is a few pages
const SCAN_SCALE = 2;                    // drawn at 2x (about 144 dpi for a letter page), enough for print

async function scannedPages(doc, options) {
  const photo = await import("./photo.js");
  let text = "";
  for (let n = 1; n <= Math.min(doc.numPages, MAX_SCANNED_PAGES) && text.length < MAX_CHARACTERS; n++) {
    const page = await doc.getPage(n);
    const viewport = page.getViewport({scale: SCAN_SCALE});
    const canvas = Object.assign(document.createElement("canvas"), {width: viewport.width, height: viewport.height});
    await page.render({canvasContext: canvas.getContext("2d"), viewport}).promise;
    const picture = await new Promise((done) => canvas.toBlob(done, "image/png"));
    text += (await photo.read(picture, options)) + "\n";
  }
  return text;
}

export async function read(file, options = {}) {
  const {onStatus} = options;
  onStatus?.({stage: "reading", pct: 0});
  const pdfjs = await import(`${PDFJS}/build/pdf.min.mjs`);
  pdfjs.GlobalWorkerOptions.workerSrc = `${PDFJS}/build/pdf.worker.min.mjs`;
  const task = pdfjs.getDocument({data: new Uint8Array(await file.arrayBuffer()), isEvalSupported: false,
    cMapUrl: `${PDFJS}/cmaps/`, cMapPacked: true, standardFontDataUrl: `${PDFJS}/standard_fonts/`});
  try {
    const doc = await task.promise;
    let text = "";
    for (let n = 1; n <= doc.numPages && text.length < MAX_CHARACTERS; n++) {
      const content = await (await doc.getPage(n)).getTextContent();
      text += content.items.map((item) => (item.str || "") + (item.hasEOL ? "\n" : "")).join("") + "\n";
      onStatus?.({stage: "reading", pct: Math.round(100 * n / doc.numPages)});
    }
    return text.trim() ? text : await scannedPages(doc, options);
  } finally { await task.destroy(); }
}
