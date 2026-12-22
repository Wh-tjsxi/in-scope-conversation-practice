// Renders the README visuals with headless Chrome (no network, no sound): the scope-lock illustration (en, zh),
// the banners (en, zh) and the social card. Output: $OUT/*.png
const { chromium } = require(process.env.PW_CORE);
const fs = require("fs"), path = require("path");
const OUT = process.env.OUT;

const C = { bg: "#faf5ee", bg2: "#fbe7da", ink: "#2b1d14", muted: "#6f5a4b", accent: "#c0521c", line: "#ead9c8",
            ok: "#2f6b3f", okSoft: "#e2efe4", no: "#a5321f", noSoft: "#f6dfda", card: "#fffdf9" };
const SERIF = "Georgia, 'Times New Roman', 'Songti SC', serif";
const SANS = "-apple-system, 'Segoe UI', Helvetica, Arial, 'PingFang SC', sans-serif";

const TEXT = {
  en: {
    title: "How Mia stays inside your words",
    yours: "Your words", yoursNote: "from your word list and your lesson",
    writes: "Mia writes three replies at once", writesNote: "every word is checked against your words as it is written",
    hear: "You hear", hearNote: "the first reply that stays inside your words",
    dropped: "dropped at “oat”: not one of your words", kept: "every word is yours", slower: "also clean, finished later",
    lesson: "a word from your lesson, with its meaning", meaning: "小",
  },
  zh: {
    title: "Mia 如何始终不超出你的词",
    yours: "你的词", yoursNote: "来自你的词表和你的课文",
    writes: "Mia 同时写出三个回复", writesNote: "每写出一个词，就和你的词核对一次",
    hear: "你听到的", hearNote: "第一句完全在你词汇范围内的回复",
    dropped: "在 “oat” 处丢弃：这不是你认识的词", kept: "每个词你都认识", slower: "也合格，但写完得更晚",
    lesson: "课文里的新词，意思写在下面", meaning: "小",
  },
};

const known = ["hi", "a", "big", "latte", "coffee", "please", "thank you", "sure", "here", "you", "go", "or", "milk", "with"];
const chip = (w, extra = "") => `<span class="chip ${extra}">${w}</span>`;
const word = (w, cls) => `<span class="w ${cls}">${w}</span>`;

function scope(lang) {
  const t = TEXT[lang];
  return `
<style>
  * { box-sizing: border-box; margin: 0; }
  body { width: 1280px; background: linear-gradient(135deg, ${C.bg}, ${C.bg2}); font-family: ${SANS}; color: ${C.ink}; }
  .wrap { padding: 44px 48px 48px; }
  h1 { font-family: ${SERIF}; font-weight: 600; font-size: 38px; margin-bottom: 30px; }
  .cols { display: grid; grid-template-columns: 300px 1fr 300px; gap: 22px; align-items: stretch; }
  .col { background: ${C.card}; border: 1px solid ${C.line}; border-radius: 18px; padding: 22px 22px 24px; }
  .h { font-weight: 700; font-size: 20px; } .n { color: ${C.muted}; font-size: 15px; margin: 4px 0 16px; line-height: 1.35; }
  .chips { display: flex; flex-wrap: wrap; gap: 8px; }
  .chip { border: 1px solid ${C.line}; background: #fff; border-radius: 999px; padding: 5px 12px; font-size: 17px; }
  .chip.lesson { border-color: ${C.accent}; color: ${C.accent}; font-weight: 600; }
  .row { border-radius: 12px; padding: 12px 14px; margin-bottom: 12px; border: 1px solid ${C.line}; background: #fff; }
  .row:last-child { margin-bottom: 0; }
  .words { font-size: 20px; line-height: 1.6; }
  .w { padding: 1px 3px; border-radius: 4px; }
  .w.in { border-bottom: 3px solid ${C.ok}; } .w.new { border-bottom: 3px solid ${C.accent}; color: ${C.accent}; font-weight: 600; }
  .w.out { background: ${C.noSoft}; color: ${C.no}; text-decoration: line-through; font-weight: 600; }
  .w.cut { color: #c9b9ab; }
  .tag { font-size: 14px; margin-top: 6px; font-weight: 600; }
  .row.win { border: 2px solid ${C.ok}; background: ${C.okSoft}; } .row.win .tag { color: ${C.ok}; }
  .row.drop { background: #fff; } .row.drop .tag { color: ${C.no}; }
  .row.late .tag { color: ${C.muted}; font-weight: 500; }
  .bubble { background: #fff; border: 2px solid ${C.ok}; border-radius: 18px 18px 18px 6px; padding: 18px 16px 14px; font-size: 22px; line-height: 1.3; white-space: nowrap; }
  .gloss { display: inline-flex; flex-direction: column; align-items: center; vertical-align: top; }
  .gloss small { font-size: 15px; color: ${C.accent}; margin-top: 2px; font-weight: 600; }
  .legend { margin-top: 16px; font-size: 14px; color: ${C.muted}; display: flex; gap: 8px; align-items: center; }
  .sw { width: 18px; height: 0; border-bottom: 3px solid ${C.accent}; display: inline-block; }
  .arrow { position: relative; }
</style>
<div class="wrap">
  <h1>${t.title}</h1>
  <div class="cols">
    <div class="col">
      <div class="h">${t.yours}</div><div class="n">${t.yoursNote}</div>
      <div class="chips">${known.map((w) => chip(w)).join("")}${chip("small", "lesson")}</div>
    </div>
    <div class="col">
      <div class="h">${t.writes}</div><div class="n">${t.writesNote}</div>
      <div class="row win"><div class="words">${word("Sure!", "in")} ${word("Big", "in")} ${word("or", "in")} ${word("small", "new")}?</div><div class="tag">${t.kept}</div></div>
      <div class="row drop"><div class="words">${word("Sure,", "in")} ${word("with", "in")} ${word("oat", "out")} ${word("milk?", "cut")}</div><div class="tag">${t.dropped}</div></div>
      <div class="row late"><div class="words">${word("Sure!", "in")} ${word("Here", "in")} ${word("you", "in")} ${word("go.", "in")}</div><div class="tag">${t.slower}</div></div>
    </div>
    <div class="col">
      <div class="h">${t.hear}</div><div class="n">${t.hearNote}</div>
      <div class="bubble">Sure! Big or <span class="gloss"><span class="w new">small</span><small>${t.meaning}</small></span>?</div>
      <div class="legend"><span class="sw"></span>${t.lesson}</div>
    </div>
  </div>
</div>`;
}

const ICON = `<g transform="translate(88 98) scale(0.44)">
    <defs><linearGradient id="tile" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#d4622a"/><stop offset="1" stop-color="#a9461a"/></linearGradient></defs>
    <rect width="512" height="512" rx="116" fill="url(#tile)"/>
    <path d="M262 92h146a40 40 0 0 1 40 40v62a40 40 0 0 1-40 40h-70l-44 38 8-38h-40a40 40 0 0 1-40-40v-62a40 40 0 0 1 40-40z" fill="#fbe7da"/>
    <circle cx="291" cy="163" r="15" fill="#c0521c"/><circle cx="335" cy="163" r="15" fill="#c0521c"/><circle cx="379" cy="163" r="15" fill="#c0521c"/>
    <path d="M96 236h214v78a98 98 0 0 1-98 98h-18a98 98 0 0 1-98-98z" fill="#fff"/>
    <path d="M310 268h22a40 40 0 0 1 0 80h-22" fill="none" stroke="#fff" stroke-width="30" stroke-linecap="round"/>
    <path d="M146 150c-16 20 16 34 0 58M200 150c-16 20 16 34 0 58" fill="none" stroke="#fff" stroke-width="22" stroke-linecap="round" opacity=".9"/>
  </g>`;

function banner(lang) {
  const L = lang === "en"
    ? { title: "Speak What You Know", a: "Talk out loud with an AI partner who only uses", b: "words you already know.", c: "English or 中文 · free · no sign-up" }
    : { title: "会什么，说什么", a: "和一位只用你认识的词的 AI 伙伴", b: "开口对话。", c: "学英语或中文 · 免费 · 无需注册" };
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 420" width="1280" height="420">
  <defs><linearGradient id="bg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="${C.bg}"/><stop offset="1" stop-color="${C.bg2}"/></linearGradient></defs>
  <rect width="1280" height="420" fill="url(#bg)"/>${ICON}
  <text x="380" y="168" font-family="${SERIF}" font-size="66" font-weight="600" fill="${C.ink}">${L.title}</text>
  <text x="382" y="238" font-family="${SANS}" font-size="30" fill="${C.muted}">${L.a}</text>
  <text x="382" y="280" font-family="${SANS}" font-size="30" font-weight="700" fill="${C.accent}">${L.b}</text>
  <text x="382" y="332" font-family="${SANS}" font-size="22" fill="${C.muted}">${L.c}</text>
</svg>`;
}

(async () => {
  const b = await chromium.launch({ channel: "chrome", headless: true, args: ["--mute-audio"] });
  const shot = async (html, w, h, file, full = false) => {
    const p = await b.newPage({ viewport: { width: w, height: h }, deviceScaleFactor: 2 });
    await p.setContent(`<!DOCTYPE html><html><head><meta charset="utf-8"></head><body style="margin:0">${html}</body></html>`);
    await p.screenshot({ path: path.join(OUT, file), fullPage: full });
    await p.close();
  };
  for (const lang of ["en", "zh"]) {
    await shot(scope(lang), 1280, 400, `scope-lock-${lang}.png`, true);
    fs.writeFileSync(path.join(OUT, `banner-${lang}.svg`), banner(lang));
    await shot(banner(lang), 1280, 420, `banner-${lang}.png`);
  }
  await shot(`<div style="width:1280px;height:640px;background:linear-gradient(135deg,${C.bg},${C.bg2});display:flex;align-items:center">${banner("en")}</div>`,
             1280, 640, "social-card.png");
  await b.close();
  console.log("rendered:", fs.readdirSync(OUT).join(", "));
})().catch((e) => { console.error(e.message); process.exit(1); });
