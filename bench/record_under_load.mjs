// record_under_load.mjs - one browser learner on the site while a load test runs, recorded as video.
//
//   PW_CORE=/path/to/playwright-core node bench/record_under_load.mjs <site url> <out dir> "<caption>"
//
// Plays the first scripted talk (bench/talks.json): the partner opens, then the learner's 3 lines = 4 turns. Each turn's
// wait is measured here (click -> partner line shown), and the busy answers (429) the page retried are counted.
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PW_CORE);
const [site, outDir, caption] = process.argv.slice(2);
const here = path.dirname(new URL(import.meta.url).pathname);
const talk = JSON.parse(fs.readFileSync(path.join(here, "talks.json"), "utf8")).talks[0];
const words = JSON.parse(fs.readFileSync(path.join(here, "learners.json"), "utf8"))[talk.level];

const browser = await chromium.launch({ executablePath: "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" });
const context = await browser.newContext({ viewport: { width: 1280, height: 800 }, timezoneId: "America/New_York",
  locale: "en-US", recordVideo: { dir: outDir, size: { width: 1280, height: 800 } } });
// PAIR=zh-en: the English coffee scene (the talks are English lines); unset = the site's default for a new visitor.
if (process.env.PAIR) await context.addInitScript((p) => localStorage.setItem("pair", p), process.env.PAIR);
const page = await context.newPage();
let busy = 0;
page.on("response", (r) => { if (r.url().endsWith("/api/talk") && r.status() === 429) busy += 1; });

const lines = [caption];
async function overlay() {
  await page.evaluate((text) => {
    let box = document.getElementById("proof-caption");
    if (!box) {
      box = document.createElement("div"); box.id = "proof-caption";
      box.style.cssText = "position:fixed;top:0;left:0;right:0;z-index:99999;background:rgba(20,20,20,.88);color:#fff;" +
        "font:600 16px/1.45 -apple-system,sans-serif;padding:10px 16px;white-space:pre-line;pointer-events:none";
      document.body.append(box);
    }
    box.textContent = text;
  }, lines.join("\n"));
}

await page.goto(site);
await overlay();
await page.fill("#name", `video-${Date.now() % 100000}`);
await page.press("#name", "Enter");
await page.waitForSelector("#words:not([hidden])");
await page.fill("#material", words.join("\n"));
await page.click("#saveWords");
await page.waitForFunction(() => document.getElementById("knownCount").textContent !== "0");
await page.click("#toPractice");
await overlay();

const turns = [];
async function turn(act, said) {
  const before = await page.locator("#log .said.partner").count();
  const busyBefore = busy;
  const started = Date.now();
  await act();
  await page.waitForFunction((n) => document.querySelectorAll("#log .said.partner").length > n, before, { timeout: 120000 });
  const waited = Date.now() - started;
  const line = (await page.locator("#log .said.partner").last().innerText()).split("\n")[0];   // drop chips and ms
  turns.push({ learner_said: said, partner_line: line, wait_ms: waited, busy_answers_retried: busy - busyBefore });
  lines.push(`Turn ${turns.length}: Mia answered in ${(waited / 1000).toFixed(2)} s` +
             (busy - busyBefore ? ` (server busy ${busy - busyBefore}x, page retried)` : ""));
  await overlay();
}

await turn(() => page.click("#start"), "");
for (const said of talk.lines) {
  await page.waitForSelector("#line:not([disabled])");
  await page.fill("#line", said);
  await turn(() => page.press("#line", "Enter"), said);
  await page.waitForTimeout(1200);              // a viewer can read the line
}
await page.waitForTimeout(3000);
const video = await page.video().path();
await context.close();
await browser.close();
fs.writeFileSync(path.join(outDir, "video-turns.json"), JSON.stringify({ caption, site, video, turns }, null, 1));
console.log(JSON.stringify({ video, turns }, null, 1));
