"use strict";
// make_testset.js - draws the reader eval's test files from testset.json (the text drawn = the ground truth) with headless
// Chrome, the way e2e/run.js makes its lesson files. Writes bench/vlm_eval/files/<id>.{png,jpg,pdf} + manifest.json.
//   PW_CORE=<.../playwright-core> node bench/vlm_eval/make_testset.js
// No page here plays sound; Chrome still gets --mute-audio.
const fs = require("fs");
const path = require("path");
const { chromium } = require(process.env.PW_CORE || "playwright-core");

const HERE = __dirname;
const OUT = path.join(HERE, "files");
const CHROME = process.env.CHROME || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const set = JSON.parse(fs.readFileSync(path.join(HERE, "testset.json"), "utf8"));
fs.mkdirSync(OUT, { recursive: true });

const esc = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;");
const SANS = { en: "Helvetica, Arial, sans-serif", zh: "'PingFang SC', sans-serif" };
const SERIF = { en: "'Times New Roman', Times, serif", zh: "'Songti SC', serif" };
const HAND = { en: "'Bradley Hand', cursive", zh: "'HanziPen SC', cursive" };      // macOS fonts (checked below)

function body(item) {
  if (item.blocks) {
    const col = (b) => `<div style="flex:1"><h3 style="margin:0 0 10px">${esc(b[0])}</h3>${b.slice(1).map((l) => `<p>${esc(l)}</p>`).join("")}</div>`;
    return `<div style="display:flex;gap:44px">${item.blocks.map(col).join('<div style="border-left:1px solid #999"></div>')}</div>`;
  }
  if (item.rows) {
    const cell = (c, th) => `<${th ? "th" : "td"} style="border:1px solid #555;padding:8px 12px;text-align:left">${esc(c)}</${th ? "th" : "td"}>`;
    return `<h2 style="margin:0 0 16px">${esc(item.title)}</h2><table style="border-collapse:collapse">` +
      item.rows.map((r, i) => `<tr style="background:${i ? "#fff" : "#e8e8e8"}">${r.map((c) => cell(c, !i)).join("")}</tr>`).join("") + "</table>";
  }
  return item.lines.map((l, i) => i ? `<p style="margin:0 0 .5em">${esc(l)}</p>` : `<h2 style="margin:0 0 .6em">${esc(l)}</h2>`).join("");
}

// The page as the camera / scanner sees it. Returns {html, viewport, type, quality}
function scene(item) {
  const text = body(item);
  const page = (font, size, extra = "") =>
    `<div id="page" style="width:900px;padding:56px 64px;background:#fffdf7;color:#1d1d1d;font:${size}px/1.5 ${font};${extra}">${text}</div>`;
  switch (item.style) {
    case "print": case "textpdf":
      return { html: page(SANS[item.lang], 26), type: "png" };
    case "twocol":
      return { html: page(SERIF[item.lang], 22, "width:1100px"), type: "png" };
    case "table":
      return { html: page(SANS[item.lang], 24), type: "png" };
    case "hand":   // blue pen on ruled paper, a little crooked
      return { html: page(HAND[item.lang], 34, "color:#1b2f8a;transform:rotate(-1.2deg);" +
        "background:repeating-linear-gradient(#fffdf7 0 50px,#b9c9e8 50px 51px)"), type: "jpeg", quality: 80, desk: "#c9b99a" };
    case "photo": case "photo-hard": {
      const hard = item.style === "photo-hard";
      // the page tilted in 3D on a desk, a hand's shadow across one side, out of focus, a phone's JPEG
      const tilt = hard ? "rotateX(14deg) rotateY(-9deg) rotateZ(-5deg)" : "rotateX(9deg) rotateY(-6deg) rotateZ(-2deg)";
      const shade = hard ? "rgba(0,0,0,.55)" : "rgba(0,0,0,.35)";
      return { html: `<div style="perspective:1400px;padding:60px 40px">
        <div style="transform:${tilt};filter:blur(${hard ? 1.5 : 0.8}px) brightness(${hard ? 0.82 : 0.95}) contrast(${hard ? 0.8 : 0.95});position:relative">
        ${page(SANS[item.lang], hard ? 23 : 27)}
        <div style="position:absolute;inset:0;background:linear-gradient(110deg,transparent 45%,${shade} 100%)"></div></div></div>`,
        type: "jpeg", quality: hard ? 35 : 60, desk: "#6d5a45" };
    }
    case "scan":   // grey photocopy, a little crooked, speckled; then put in a PDF as a picture only
      return { html: `<div style="filter:grayscale(1) contrast(1.15);transform:rotate(0.8deg);position:relative">${page(SERIF[item.lang], 25)}
        <svg style="position:absolute;inset:0;width:100%;height:100%;opacity:.18"><filter id="n"><feTurbulence type="fractalNoise" baseFrequency=".9" numOctaves="2"/></filter>
        <rect width="100%" height="100%" filter="url(#n)"/></svg></div>`, type: "png" };
  }
  throw new Error("unknown style " + item.style);
}

(async () => {
  const browser = await chromium.launch({ executablePath: CHROME, headless: true, args: ["--mute-audio"] });
  const page = await browser.newPage({ viewport: { width: 1300, height: 900 }, deviceScaleFactor: 1 });
  const manifest = { made: new Date().toISOString(), fonts: {}, items: {} };

  // Are the handwriting fonts really there (not a silent fallback)? Same text measured in the font vs. the fallback.
  await page.setContent("<html><body></body></html>");
  for (const [lang, font] of Object.entries(HAND)) {
    const sample = lang === "zh" ? "我们买了白菜" : "We bought cabbage";
    manifest.fonts[font] = await page.evaluate(([f, s]) => {
      const c = document.createElement("canvas").getContext("2d");
      c.font = `40px ${f}`; const a = c.measureText(s).width;
      c.font = `40px cursive`; const b = c.measureText(s).width;
      return { available: document.fonts.check(`40px ${f.split(",")[0]}`) && a !== b, width: a, fallback_width: b };
    }, [font, sample]);
  }

  for (const item of set.items) {
    const s = scene(item);
    await page.setContent(`<html><body style="margin:0;background:${s.desk || "#fffdf7"}">
      <div id="shot" style="display:inline-block;padding:${s.desk ? 30 : 0}px">${s.html}</div></body></html>`);
    await page.evaluate(() => document.fonts.ready);
    const shot = await page.$("#shot");
    let file;
    if (item.style === "textpdf") {            // a real text PDF, made by Chrome's print (as e2e/run.js does)
      file = path.join(OUT, `${item.id}.pdf`);
      await page.pdf({ path: file, width: "1000px", height: "800px", printBackground: true });
    } else if (item.style === "scan") {         // image-only PDF: the scan picture, nothing else, on the page
      const png = await shot.screenshot({ type: "png" });
      const box = await shot.boundingBox();
      await page.setContent(`<html><body style="margin:0"><img style="display:block;width:${box.width}px"
        src="data:image/png;base64,${png.toString("base64")}"></body></html>`);
      file = path.join(OUT, `${item.id}.pdf`);
      await page.pdf({ path: file, width: `${Math.ceil(box.width)}px`, height: `${Math.ceil(box.height) + 2}px`, printBackground: true });
    } else {
      file = path.join(OUT, `${item.id}.${s.type === "jpeg" ? "jpg" : "png"}`);
      await shot.screenshot({ path: file, type: s.type, quality: s.quality });
    }
    manifest.items[item.id] = { file: path.basename(file), bytes: fs.statSync(file).size };
    console.log(item.id, path.basename(file), fs.statSync(file).size, "bytes");
  }
  fs.writeFileSync(path.join(OUT, "manifest.json"), JSON.stringify(manifest, null, 2));
  console.log("fonts:", JSON.stringify(manifest.fonts));
  await browser.close();
})().catch((e) => { console.error(e); process.exit(1); });
