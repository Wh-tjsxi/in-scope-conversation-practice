"use strict";
// e2e/run.js - drives the practice page in Chrome the way a learner uses it, records a video of each scenario with a
// caption overlay that says what is being checked, and writes PASS/FAIL lines with their evidence.
// Run and settings: see e2e/README.md.
const fs = require("fs");
const path = require("path");
const { execFileSync } = require("child_process");
const { chromium } = require(process.env.PW_CORE || "playwright-core");

const ROOT = path.resolve(__dirname, "..");
const OUT = process.env.E2E_OUT || path.join(ROOT, "e2e-out");
const CHROME = process.env.CHROME || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const LOCAL = process.env.E2E_LOCAL || "http://127.0.0.1:8080";
const PUBLIC = process.env.E2E_PUBLIC || "https://wh-tjsxi--scene-practice-site-serve.us-east.modal.run";
const STAMP = new Date().toISOString().replace(/[-:]/g, "").slice(0, 15).replace("T", "-");   // 20261221-153000
const SIZE = { width: 1280, height: 800 };
const TURN_TIMEOUT = 420_000;          // a sleeping GPU takes about 2 minutes to wake
fs.mkdirSync(OUT, { recursive: true });

const results = [];
let gpuTurns = 0;                      // /talk answers with a partner line (200): each one is real GPU work
let current = null;                    // the scenario running now (its video is saved even if it crashes)
const logFile = path.join(OUT, `run-${STAMP}.log`);
function log(text) { console.log(text); fs.appendFileSync(logFile, text + "\n"); }
const sleep = (ms) => new Promise((done) => setTimeout(done, ms));

// Injected in every page: a caption box for the video, and a record of everything the speech bubble showed.
const INIT = `(() => {
  window.__bubbles = [];
  window.__cap = (text, kind) => {
    let box = document.getElementById("__e2ecap");
    if (!box) { box = document.createElement("div"); box.id = "__e2ecap"; document.documentElement.append(box); }
    box.style.cssText = "position:fixed;left:50%;bottom:14px;transform:translateX(-50%);z-index:2147483647;max-width:92%;" +
      "padding:10px 16px;border-radius:10px;background:rgba(15,15,15,.88);color:#fff;font:600 17px/1.35 system-ui,sans-serif;" +
      "pointer-events:none;border:3px solid " + (kind === "pass" ? "#2e9e5b" : kind === "fail" ? "#e03a3a" : "#777");
    box.textContent = text;
  };
  document.addEventListener("DOMContentLoaded", () => {
    const b = document.getElementById("bubble");
    if (b) new MutationObserver(() => window.__bubbles.push(b.textContent))
      .observe(b, { childList: true, characterData: true, subtree: true });
  });
})();`;

// Headless Chrome has no audio: the speech scenario swaps speechSynthesis for a recorder.
const SPEECH_STUB = `(() => {
  window.__spoken = [];
  const fake = { speaking: false, pending: false, paused: false,
    speak(u) { window.__spoken.push({ text: u.text, lang: u.lang }); setTimeout(() => u.onend && u.onend(), 1500); },
    cancel() {}, pause() {}, resume() {}, getVoices() { return []; }, addEventListener() {}, removeEventListener() {} };
  Object.defineProperty(window, "speechSynthesis", { value: fake, configurable: true });
  if (!window.SpeechSynthesisUtterance) window.SpeechSynthesisUtterance = class { constructor(t) { this.text = t; } };
})();`;

// Headless Chrome plays Web Audio into nothing: record every buffer the page schedules (samples, when it is to play,
// the wall clock then) to check the stream, and to lay that exact audio back onto the video. Also the face's state.
const AUDIO_TAP = `(() => {
  window.__played = []; window.__faceStates = [];
  const start = AudioBufferSourceNode.prototype.start;
  AudioBufferSourceNode.prototype.start = function (when, ...rest) {
    const b = this.buffer, ctx = this.context;
    if (b && b.length > 1) {
      const d = b.getChannelData(0), pcm = new Array(d.length);
      for (let i = 0; i < d.length; i++) pcm[i] = Math.round(Math.max(-1, Math.min(1, d[i])) * 32767);
      window.__played.push({ when: when || ctx.currentTime, now: ctx.currentTime, wall: Date.now(), rate: b.sampleRate,
                             duration: b.duration, pcm });
    }
    return start.call(this, when, ...rest);
  };
  document.addEventListener("DOMContentLoaded", () => {
    const s = document.getElementById("faceStage");
    if (s) new MutationObserver(() => window.__faceStates.push({ state: s.dataset.state, wall: Date.now() }))
      .observe(s, { attributes: true, attributeFilter: ["data-state"] });
  });
})();`;

async function caption(page, text, kind) {
  await page.evaluate(([t, k]) => window.__cap && window.__cap(t, k), [text, kind]).catch(() => {});
}

async function scenario(browser, name, title, extraInit) {
  const context = await browser.newContext({ viewport: SIZE, locale: "en-US", timezoneId: "America/New_York",
                                             recordVideo: { dir: OUT, size: SIZE } });
  await context.addInitScript(INIT);
  if (extraInit) await context.addInitScript(extraInit);
  const page = await context.newPage();
  const sc = { name, title, context, page, t0: Date.now(), talks: [], entries: [] };
  page.on("response", async (r) => {
    if (r.url().endsWith("/api/talk") && r.request().method() === "POST") {
      sc.talks.push({ status: r.status(), at: Date.now() });
      if (r.status() === 200) gpuTurns++;
    }
    if (/\/api\/learners\/[^/]+\/entries$/.test(r.url()) && r.request().method() === "GET" && r.ok()) {
      sc.entries = (await r.json().catch(() => ({}))).entries || sc.entries;
    }
  });
  log(`\n=== ${name}: ${title} ===`);
  current = sc;
  return sc;
}

async function check(sc, name, status, evidence) {   // status: true (PASS), false (FAIL) or "NOT EXERCISED"
  const word = status === true ? "PASS" : status === false ? "FAIL" : status;
  const at = ((Date.now() - sc.t0) / 1000).toFixed(1);
  results.push({ scenario: sc.name, check: name, result: word, at_video_s: Number(at), evidence });
  log(`${word} [${sc.name} @${at}s] ${name} -- ${typeof evidence === "string" ? evidence : JSON.stringify(evidence)}`);
  await caption(sc.page, `${word}: ${name}`, status === true ? "pass" : status === false ? "fail" : "");
  if (status !== true) {
    await sc.page.screenshot({ path: path.join(OUT, `${sc.name}-${results.length}-${word.replace(/ /g, "_")}.png`) });
  }
  await sleep(1200);
}

async function finish(sc) {
  await sc.page.screenshot({ path: path.join(OUT, `${sc.name}-final.png`) });
  const video = sc.page.video();
  await sc.context.close();
  const webm = path.join(OUT, `${sc.name}.webm`);
  fs.renameSync(await video.path(), webm);
  try {
    execFileSync("ffmpeg", ["-y", "-loglevel", "error", "-i", webm, "-c:v", "libx264", "-pix_fmt", "yuv420p",
                            "-movflags", "+faststart", webm.replace(/\.webm$/, ".mp4")]);
    fs.unlinkSync(webm);
    log(`video: ${webm.replace(/\.webm$/, ".mp4")}`);
  } catch (e) { log(`video: ${webm} (no mp4: ${e.message})`); }
}

// ---------- steps a learner takes ----------
async function pickPair(sc, optionText) {
  const { page } = sc;
  await caption(page, `Pick the language pair from the custom dropdown: "${optionText}"`);
  await page.click(".dd-btn");
  await page.waitForSelector("#pairList:not([hidden])");
  await sleep(700);
  await page.click(`#pairList li:text-is("${optionText}")`);
  await sleep(600);
}

async function signIn(sc, name) {
  const { page } = sc;
  await caption(page, `Sign in as a guest with the practice name ${name}`);
  await page.click("#name");
  await page.type("#name", name, { delay: 40 });
  await page.click("#nameForm button");
  await page.waitForSelector("#words:not([hidden])", { timeout: TURN_TIMEOUT });
}

async function addWords(sc, words) {
  const { page } = sc;
  await caption(page, "Step 2: paste a small word list and add it");
  await page.fill("#material", words);
  await sleep(800);
  await page.click("#saveWords");
  await page.waitForFunction(() => /Added|新增/.test(document.getElementById("wordsMsg").textContent), null,
                             { timeout: TURN_TIMEOUT });
  await sleep(800);
}

// One partner line: `act` makes the page ask for it. Returns what was sent and answered.
async function partnerLine(sc, act, entriesFromPage = true) {
  const { page } = sc;
  const before = await page.locator("#log .said.partner").count();
  if (entriesFromPage) {             // the learner's words right now (they change when a "+ word" is clicked)
    sc.entries = await page.evaluate(async (id) =>
      (await (await fetch(`/api/learners/${encodeURIComponent(id)}/entries`)).json()).entries, sc.learner);
  }
  const answer = page.waitForResponse((r) => r.url().endsWith("/api/talk") && r.status() !== 429,
                                      { timeout: TURN_TIMEOUT });
  await act();
  const response = await answer;
  const sent = response.request().postDataJSON();
  const data = await response.json();
  await page.waitForFunction((n) => document.querySelectorAll("#log .said.partner").length > n, before,
                             { timeout: 30_000 });
  await sleep(900);
  return { sent, data, entries: [...sc.entries] };
}

async function say(sc, text) {
  await sc.page.click("#line");
  await sc.page.type("#line", text, { delay: 70 });
  await sc.page.click("#send");
}

// The checks every real partner line goes through.
async function checkLine(sc, turn, label) {
  const { page } = sc;
  const { data, sent, entries } = turn;
  const shown = await page.evaluate(() => {
    const items = document.querySelectorAll("#log .said.partner"), last = items[items.length - 1].cloneNode(true);
    const marks = [...last.querySelectorAll("mark.new")].map((m) => m.textContent);
    last.querySelectorAll(".adds,.meta").forEach((n) => n.remove());
    return { log: last.textContent, bubble: document.getElementById("bubble").textContent, marks,
             bubbleMarks: [...document.querySelectorAll("#bubble mark.new")].map((m) => m.textContent) };
  });
  await check(sc, `${label}: partner reply appears`, shown.log === data.line && shown.bubble === data.line,
              { line: data.line, source: data.source, turn_ms: data.turn_ms, in_log: shown.log, in_bubble: shown.bubble });

  const caseFile = path.join(OUT, `scope-case-${sc.name}.json`);
  fs.writeFileSync(caseFile, JSON.stringify({ scene_id: sent.scene_id, entries, conversation: sent.conversation,
                                              line: data.line, reported_new_words: data.new_words }));
  const verdict = JSON.parse(execFileSync(path.join(ROOT, ".venv/bin/python"),
                                          [path.join(__dirname, "scope_check.py"), caseFile], { cwd: ROOT }).toString());
  await check(sc, `${label}: words in scope (project's own scope code)`, verdict.within_allowance && verdict.matches_server,
              { new_words: verdict.outside_scope, allowed: verdict.allowed, after_goodbye: verdict.after_goodbye,
                server_said: data.new_words, words: verdict.words });

  const norm = (w) => w.toLowerCase().replace(/\s+/g, "");
  const marked = new Set(shown.marks.map(norm)), bubbleMarked = new Set(shown.bubbleMarks.map(norm));
  const ok = data.new_words.every((w) => marked.has(norm(w)) && bubbleMarked.has(norm(w)))
             && (data.new_words.length > 0 || shown.marks.length === 0);
  await check(sc, `${label}: new words marked`, ok, { new_words: data.new_words, marks_in_log: shown.marks,
                                                      marks_in_bubble: shown.bubbleMarks });
  return data;
}

// Scenarios 1 and 2: a whole conversation, with "+ word" and My words checked.
async function conversation(browser, cfg) {
  const sc = await scenario(browser, cfg.name, cfg.title);
  const { page } = sc;
  sc.learner = `e2e-${STAMP}-${cfg.suffix}`;
  await page.goto(LOCAL);
  await caption(page, cfg.title);
  await sleep(2000);
  await pickPair(sc, cfg.option);
  const picked = await page.evaluate(() => ({ button: document.querySelector(".dd-btn").textContent,
    select: document.getElementById("pair").value, lang: document.documentElement.lang,
    title: document.querySelector("#signin h2").textContent, region: document.getElementById("region").closest("label").hidden }));
  await check(sc, "pair picked via the custom dropdown; page text follows", picked.button === cfg.option &&
              picked.select === cfg.pair && picked.lang === cfg.lang && picked.title === cfg.welcome && picked.region, picked);
  await signIn(sc, sc.learner);
  await check(sc, "guest sign-in opens step 2 (My words)", true, `learner ${sc.learner}`);
  await addWords(sc, cfg.words);
  const count = Number(await page.textContent("#knownCount"));
  await check(sc, "word list saved", count > 0, { message: await page.textContent("#wordsMsg"), known: count });
  await caption(page, "Step 3: go practise and start the scene");
  await page.click("#toPractice");
  await page.waitForSelector("#practice:not([hidden])");
  await sleep(1000);

  let added = null;
  const lines = [...cfg.lines];
  const turns = [["opening line", () => page.click("#start")]];
  for (const text of lines) turns.push([`after "${text}"`, () => say(sc, text)]);
  for (let i = 0; i < turns.length; i++) {
    const [label, act] = turns[i];
    await caption(page, `Partner line ${i + 1} (${label}): waiting for the real GPU…`);
    const data = await checkLine(sc, await partnerLine(sc, act), `line ${i + 1}`);
    if (!added && data.new_words.length) {
      added = data.new_words[0];
      await caption(page, `Click "+ ${added}" to save the new word`);
      await sleep(800);
      await page.locator("#log .said.partner").last().locator(".adds button").first().click();
      await page.waitForFunction(() => document.querySelector("#log .adds button.done"), null, { timeout: 30_000 });
      await check(sc, `"+ ${added}" button turns into ✓`, true, await page.locator("#log .adds button.done").first().textContent());
    }
    // No new word seen yet: up to two extra plain turns before the goodbye, so "+ word" gets exercised.
    if (i === turns.length - 1 && !added && cfg.extra.length && turns.length < cfg.lines.length + 3) {
      turns.push([`after "${cfg.extra[0]}"`, ((text) => () => say(sc, text))(cfg.extra.shift())]);
    }
  }
  await caption(page, `Say goodbye: "${cfg.goodbye}" (the partner may now use NO new words)`);
  const bye = await checkLine(sc, await partnerLine(sc, () => say(sc, cfg.goodbye)), "goodbye line");
  await check(sc, "goodbye line brings no new words", bye.new_words.length === 0, { line: bye.line, new_words: bye.new_words });

  if (added) {
    await caption(page, `Open My words: "${added}" should be in the list now`);
    await page.click('.steps button[data-step="words"]');
    await page.waitForSelector("#words:not([hidden])");
    await sleep(2500);
    const chips = await page.$$eval("#known .chip", (cs) => cs.map((c) => c.textContent));
    await check(sc, `"${added}" appears in My words`, chips.map((c) => c.toLowerCase()).includes(added.toLowerCase()),
                { chips });
  } else {
    await check(sc, '"+ word" adds the word to My words', "NOT EXERCISED", "the partner used no new word in this run");
  }
  await finish(sc);
}

async function quickStart(sc, base, learner, words, option = "中文 → English（我在学英语）") {
  sc.learner = learner;
  await sc.page.goto(base);
  await caption(sc.page, sc.title);
  await sleep(1500);
  await pickPair(sc, option);
  await signIn(sc, learner);
  if (words) await addWords(sc, words);
  await sc.page.click("#toPractice");
  await sc.page.waitForSelector("#practice:not([hidden])");
  await sleep(800);
}

// Scenario 3: the server is busy twice (429, Retry-After: 1), then answers.
async function busy(browser) {
  const sc = await scenario(browser, "3-busy-retry", "Scenario 3: the server is busy (two 429s), the page waits and retries");
  let mocked = 0;
  await sc.page.route("**/api/talk", async (route) => {
    if (mocked < 2) {
      mocked++;
      await sleep(1500);
      return route.fulfill({ status: 429, headers: { "Retry-After": "1" }, contentType: "application/json",
                             body: JSON.stringify({ detail: "busy: try again in a moment" }) });
    }
    return route.continue();
  });
  await quickStart(sc, LOCAL, `e2e-${STAMP}-ux`, "hello\nthank you\nhow much is it\nI want a latte please");
  await caption(sc.page, "Start the scene: the first two /api/talk calls are answered 429 (busy)");
  const turn = await partnerLine(sc, () => sc.page.click("#start"));
  const seen = await sc.page.evaluate(() => window.__bubbles);
  const note = "现在练习的人很多，请稍等…";
  await check(sc, "busy note shown while retrying", seen.includes(note), { bubble_texts_seen: [...new Set(seen)] });
  await check(sc, "reply still arrives after the 429s", sc.talks.length === 3 && turn.data.line.length > 0,
              { talk_statuses: sc.talks.map((t) => t.status), line: turn.data.line });
  await finish(sc);
}

// Scenario 4: a daily-limit refusal (429, Retry-After: 3600) is shown and not retried.
async function dailyLimit(browser) {
  const sc = await scenario(browser, "4-daily-limit", "Scenario 4: today's allowance is used up (429, Retry-After 3600)");
  const detail = "That's today's guest allowance: sign in for more, or come back tomorrow. " +
                 "今天的访客额度已用完：登录可获得更多，或明天再来。";
  await sc.page.route("**/api/talk", (route) => route.fulfill({ status: 429, headers: { "Retry-After": "3600" },
    contentType: "application/json", body: JSON.stringify({ detail, limit: "visitor_day" }) }));
  await quickStart(sc, LOCAL, `e2e-${STAMP}-ux`);
  await caption(sc.page, "Start the scene: /api/talk answers 429 with Retry-After 3600");
  await sc.page.click("#start");
  await sc.page.waitForFunction(() => document.getElementById("practiceMsg").textContent.length > 0, null,
                                { timeout: TURN_TIMEOUT });
  await caption(sc.page, "Watching for 10 s: the page must not retry");
  await sleep(10_000);
  const msg = await sc.page.textContent("#practiceMsg");
  await check(sc, "refusal message shown", msg.includes(detail), { practiceMsg: msg });
  await check(sc, "no retries (exactly 1 /api/talk request)", sc.talks.length === 1,
              { talk_requests: sc.talks.length });
  await finish(sc);
}

// Scenario 5: with "read aloud" on, the partner's line goes to speechSynthesis.speak.
async function speech(browser) {
  const sc = await scenario(browser, "5-speech", "Scenario 5: read aloud on -> speechSynthesis.speak gets the line",
                            SPEECH_STUB);
  // The open-model voice is tested in scenarios 7-8; here /api/speak is "not here", so the browser voice speaks.
  await sc.page.route("**/api/speak", (route) => route.fulfill({ status: 404, contentType: "application/json",
                                                                 body: JSON.stringify({ detail: "no voice server here" }) }));
  await quickStart(sc, LOCAL, `e2e-${STAMP}-ux`);
  await caption(sc.page, "Tick \"read aloud\", then start the scene");
  await sc.page.check("#speak");
  const turns = [await partnerLine(sc, () => sc.page.click("#start"))];
  turns.push(await partnerLine(sc, () => say(sc, "How much is it?")));
  const spoken = await sc.page.evaluate(() => window.__spoken);
  const want = turns.map((t) => ({ text: t.data.line, lang: "en-US" }));
  await check(sc, "speak() called with each partner line, English voice", JSON.stringify(spoken) === JSON.stringify(want),
              { spoken, expected: want });
  await finish(sc);
}

// Scenario 7: the partner's lines in the open-model voice (real scene GPU + real voice GPU). Checks per line: the page
// asked /api/speak for that line, the sound came from it (not the browser voice), its chunks were scheduled back to
// back, how soon the sound started after the line arrived, and that the face's mouth opened with the sound. The audio
// the page played is saved as a WAV and laid onto the video (<name>-with-audio.mp4).
async function voice(browser, cfg) {
  const sc = await scenario(browser, cfg.name, cfg.title, SPEECH_STUB + AUDIO_TAP);
  const speaks = [];
  sc.page.on("request", (r) => { if (r.url().endsWith("/api/speak")) speaks.push({ body: r.postDataJSON(), at: Date.now() }); });
  sc.page.on("response", (r) => { if (r.url().endsWith("/api/talk") && r.status() === 200) sc.lineAt = Date.now(); });
  await quickStart(sc, LOCAL, `e2e-${STAMP}-${cfg.suffix}`, cfg.words, cfg.option);
  await check(sc, "\"read aloud\" is on by default", await sc.page.isChecked("#speak"), {});
  const acts = [() => sc.page.click("#start"), ...cfg.lines.map((text) => () => say(sc, text))];
  for (const [i, act] of acts.entries()) {
    const before = await sc.page.evaluate(() => window.__played.length);
    await caption(sc.page, `Line ${i + 1}: the partner answers, read aloud by the open-model voice`);
    const turn = await partnerLine(sc, act, false);
    await sc.page.waitForFunction((n) => window.__played.length > n, before, { timeout: 10_000 }).catch(() => {});
    const played = await sc.page.evaluate((n) => window.__played.slice(n).map((p) => ({ ...p, pcm: undefined })), before);
    const lastEnd = played.length ? Math.max(...played.map((p) => p.wall + (p.when - p.now + p.duration) * 1000)) : 0;
    await sleep(Math.max(0, lastEnd - Date.now()) + 1500);       // let the whole line play (on the video too)
    const all = await sc.page.evaluate((n) => window.__played.slice(n).map((p) => ({ ...p, pcm: undefined })), before);
    const spoken = await sc.page.evaluate(() => window.__spoken.map((s) => s.text));
    const asked = speaks.filter((s) => s.body.text === turn.data.line);
    await check(sc, `line ${i + 1}: /api/speak asked for the partner's line in ${cfg.language}`,
                asked.length === 1 && asked[0].body.language === cfg.language, { line: turn.data.line, requests: asked.map((s) => s.body) });
    const firstWall = all.length ? Math.min(...all.map((p) => p.wall + (p.when - p.now) * 1000)) : null;
    await check(sc, `line ${i + 1}: heard in the open-model voice, not the browser's`, all.length > 0 && !spoken.includes(turn.data.line),
                { chunks: all.length, audio_s: +all.reduce((a, p) => a + p.duration, 0).toFixed(2), browser_voice_said: spoken });
    let gaps = 0;
    const sorted = [...all].sort((a, b) => a.when - b.when);
    for (let k = 1; k < sorted.length; k++) if (sorted[k].when - (sorted[k - 1].when + sorted[k - 1].duration) > 0.005) gaps++;
    await check(sc, `line ${i + 1}: audio chunks play back to back (no gaps)`, all.length > 0 && gaps === 0,
                { chunks: sorted.length, gaps });
    const soundMs = firstWall && sc.lineAt ? Math.round(firstWall - sc.lineAt) : null;
    await check(sc, `line ${i + 1}: sound starts within 3 s of the line arriving (guard; bench p90 2.3 s)`, soundMs !== null && soundMs < 3000,
                { line_arrived_to_sound_ms: soundMs });
    const states = await sc.page.evaluate(() => window.__faceStates);
    const opened = states.filter((s) => s.state === "speaking" && firstWall && Math.abs(s.wall - firstWall) < 400);
    const faceOn = await sc.page.evaluate(() => !!window.partnerFace);
    await check(sc, `line ${i + 1}: the face starts speaking with the sound`, faceOn ? opened.length > 0 : "NOT EXERCISED",
                { face_running: faceOn, speaking_at_ms_from_sound: opened.map((s) => Math.round(s.wall - firstWall)) });
  }
  // The exact audio the page scheduled, placed on the video's clock.
  const played = await sc.page.evaluate(() => window.__played);
  await finish(sc);
  if (played.length) {
    const rate = played[0].rate, at = (p) => p.wall + (p.when - p.now) * 1000 - sc.t0;
    const length = Math.ceil(Math.max(...played.map((p) => at(p) / 1000 + p.duration)) * rate) + rate;
    const pcm = Buffer.alloc(length * 2);
    for (const p of played) {
      const offset = Math.round(at(p) / 1000 * rate);
      p.pcm.forEach((v, k) => { if (offset + k >= 0 && offset + k < length) pcm.writeInt16LE(v, (offset + k) * 2); });
    }
    const header = Buffer.alloc(44);
    header.write("RIFF", 0); header.writeUInt32LE(36 + pcm.length, 4); header.write("WAVEfmt ", 8);
    header.writeUInt32LE(16, 16); header.writeUInt16LE(1, 20); header.writeUInt16LE(1, 22); header.writeUInt32LE(rate, 24);
    header.writeUInt32LE(rate * 2, 28); header.writeUInt16LE(2, 32); header.writeUInt16LE(16, 34);
    header.write("data", 36); header.writeUInt32LE(pcm.length, 40);
    const wav = path.join(OUT, `${sc.name}-played.wav`);
    fs.writeFileSync(wav, Buffer.concat([header, pcm]));
    try {
      execFileSync("ffmpeg", ["-y", "-loglevel", "error", "-i", path.join(OUT, `${sc.name}.mp4`), "-i", wav,
                              "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac",
                              path.join(OUT, `${sc.name}-with-audio.mp4`)]);
      log(`video with the played audio: ${path.join(OUT, `${sc.name}-with-audio.mp4`)}`);
    } catch (e) { log(`played audio: ${wav} (not muxed: ${e.message})`); }
  }
}

// Scenario 8: the voice is refused (429) or slow (no sound within 1.5 s): the browser's voice says the line at once,
// and on "slow" the /api/speak request is left to finish (it wakes the voice GPU), its late audio not played.
async function voiceFallback(browser, cfg) {
  const sc = await scenario(browser, cfg.name, cfg.title, SPEECH_STUB + AUDIO_TAP);
  const line = "Hi! What would you like to drink?";
  await sc.page.route("**/api/talk", (route) => route.fulfill({ status: 200, contentType: "application/json",
    body: JSON.stringify({ line, source: "race", new_words: [], turn_ms: 0, attempts: [] }) }));
  let finished = 0;
  await sc.page.route("**/api/speak", async (route) => {
    if (cfg.kind === "refused") {
      return route.fulfill({ status: 429, headers: { "Retry-After": "40" }, contentType: "application/json",
                             body: JSON.stringify({ detail: "Too many requests in a minute", limit: "minute" }) });
    }
    await sleep(4000);                                      // a waking GPU: the first audio comes late
    finished++;
    return route.fulfill({ status: 200, headers: { "x-audio-sample-rate": "24000" }, contentType: "audio/pcm",
                           body: Buffer.alloc(48000) });
  });
  await quickStart(sc, LOCAL, `e2e-${STAMP}-${cfg.suffix}`);
  await caption(sc.page, cfg.title);
  const shown = Date.now();
  await partnerLine(sc, () => sc.page.click("#start"), false);
  await sc.page.waitForFunction((t) => window.__spoken.some((s) => s.text === t), line, { timeout: 5000 }).catch(() => {});
  const spokenAt = Date.now();
  const spoken = await sc.page.evaluate(() => window.__spoken);
  await check(sc, `the browser's voice says the line instead (${cfg.kind})`, spoken.some((s) => s.text === line),
              { spoken, ms_after_line_shown: spokenAt - shown });
  if (cfg.kind === "slow") {
    await sleep(4000);
    const played = await sc.page.evaluate(() => window.__played.length);
    await check(sc, "the slow request still finished (it is the GPU wake-up), its late audio not played",
                finished === 1 && played === 0, { speak_requests_finished: finished, buffers_played: played });
  }
  await finish(sc);
}

// Scenario 6: a Chinese line with a new word (a canned /talk answer, no GPU): marked, "+ 冰" saves it to My words.
async function chineseMark(browser) {
  const sc = await scenario(browser, "6-zh-new-word-canned", "Scenario 6: Chinese partner line with a new word (canned answer, tests the page only)");
  const line = "好的，这是你的冰拿铁。";
  await sc.page.route("**/api/talk", (route) => route.fulfill({ status: 200, contentType: "application/json",
    body: JSON.stringify({ line, source: "race", new_words: ["冰"], turn_ms: 0, attempts: [] }) }));
  sc.learner = `e2e-${STAMP}-zh6`;
  await sc.page.goto(LOCAL);
  await caption(sc.page, sc.title);
  await sleep(1500);
  await pickPair(sc, "English → 中文 (learning Chinese)");
  await signIn(sc, sc.learner);
  await addWords(sc, "你好\n好的");
  await sc.page.click("#toPractice");
  await sc.page.waitForSelector("#practice:not([hidden])");
  await caption(sc.page, `Start: the (canned) line "${line}" has one new word, 冰`);
  await sc.page.click("#start");
  await sc.page.waitForSelector("#log .said.partner");
  await sleep(1200);
  const marks = await sc.page.$$eval("#log mark.new, #bubble mark.new", (ms) => ms.map((m) => m.textContent));
  await check(sc, "冰 is marked in the log and the bubble", JSON.stringify(marks) === JSON.stringify(["冰", "冰"]), { marks });
  await caption(sc.page, 'Click "+ 冰"');
  await sc.page.click("#log .adds button");
  await sc.page.waitForSelector("#log .adds button.done");
  await sc.page.click('.steps button[data-step="words"]');
  await sc.page.waitForSelector("#words:not([hidden])");
  await sleep(2500);
  const chips = await sc.page.$$eval("#known .chip", (cs) => cs.map((c) => c.textContent));
  await check(sc, "冰 appears in My words", chips.includes("冰"), { chips });
  await finish(sc);
}

// Scenario C: the top-right Log in opens a menu of the providers that are on.
async function loginMenu(browser) {
  const sc = await scenario(browser, "C-login-menu", "Scenario C: top-right Log in menu (providers google + github)");
  await sc.page.route("**/auth/me", (route) => route.fulfill({ status: 200, contentType: "application/json",
    body: JSON.stringify({ account: null, providers: ["google", "github"], allowance: { guest: 8, signed_in: 60 } }) }));
  await sc.page.goto(LOCAL);
  await caption(sc.page, sc.title);
  await sc.page.waitForSelector(".login-btn");
  await sleep(1500);
  const box = await sc.page.locator(".login-btn").boundingBox();
  await check(sc, "Log in button sits top right", box.x > SIZE.width * 0.75 && box.y < 80, box);
  await caption(sc.page, "Click Log in");
  await sc.page.click(".login-btn");
  await sleep(1200);
  const menu = await sc.page.evaluate(() => {
    const list = document.querySelector(".who .login .dd-list");
    return { visible: !!list && !list.hidden, expanded: document.querySelector(".login-btn").getAttribute("aria-expanded"),
             links: [...list.querySelectorAll("a")].map((a) => ({ href: a.getAttribute("href"), text: a.textContent.trim() })) };
  });
  await check(sc, "menu opens with Google and GitHub links", menu.visible && menu.expanded === "true" &&
              JSON.stringify(menu.links.map((l) => l.href)) === JSON.stringify(["/auth/google/start", "/auth/github/start"]),
              menu);
  await check(sc, "links not followed (still on the page)", sc.page.url() === LOCAL + "/", sc.page.url());
  await finish(sc);
}

// Scenario B: the public site; a guest plays until the 9th partner line is refused.
async function publicGuest(browser) {
  const sc = await scenario(browser, "B-public-guest-limit", "Scenario B: public site, guest plays until the daily allowance (8 lines) ends");
  const { page } = sc;
  const sends = [];                    // the guest may send 6 requests a minute: keep under that
  page.on("request", (r) => { if (r.url().includes("/api/")) sends.push(Date.now()); });
  await quickStart(sc, PUBLIC, `e2e-${STAMP}-pub`, "hello\nhi\nthank you\nhow much is it\nI want a latte please\nyes\nokay");
  const note = await page.textContent("#guestNote").catch(() => "");
  log(`guest note on the sign-in step: ${note}`);
  const lines = ["Hi!", "I want a latte, please.", "How much is it?", "Thank you!", "Yes.", "Okay.", "Thank you very much!",
                 "Hello again!", "One more, please."];
  let refusedAt = null, refusal = null;
  for (let n = 1; n <= 10 && !refusedAt; n++) {
    const waitMs = Math.max(0, (sends.length >= 4 ? sends[sends.length - 4] + 61_000 : 0) - Date.now());
    if (waitMs) { await caption(page, `Pausing ${Math.round(waitMs / 1000)} s so the 6-a-minute rule is not what stops us`); await sleep(waitMs); }
    await caption(page, `Public site: partner line ${n} of the guest's day`);
    const act = n === 1 ? () => page.click("#start") : () => say(sc, lines[n - 2]);
    const before = sc.talks.length;
    const answered = page.waitForResponse((r) => r.url().endsWith("/api/talk"), { timeout: TURN_TIMEOUT });
    await act();
    const response = await answered;
    if (response.status() === 200) {
      await page.waitForFunction((k) => document.querySelectorAll("#log .said.partner").length >= k, n, { timeout: 30_000 });
      log(`line ${n}: 200 ${JSON.stringify((await response.json()).line)}`);
      await sleep(1500);
      continue;
    }
    refusedAt = n;
    refusal = { status: response.status(), retry_after: response.headers()["retry-after"], body: await response.json().catch(() => null) };
    log(`line ${n}: refused ${JSON.stringify(refusal)}`);
    await caption(page, "Refused: watching 15 s for retries");
    await sleep(15_000);
    refusal.talk_requests_for_this_line = sc.talks.length - before;
  }
  const msg = await page.textContent("#practiceMsg");
  await check(sc, "the 9th partner line is refused (guest allowance 8/day)", refusedAt === 9 && refusal.body?.limit === "visitor_day",
              { refused_at_line: refusedAt, refusal });
  await check(sc, "refusal message shown on the page", !!refusal && msg.includes(refusal.body?.detail || "\u0000"), { practiceMsg: msg });
  await check(sc, "no retry storm (1 request for the refused line)", refusal?.talk_requests_for_this_line === 1,
              { talk_requests_for_refused_line: refusal?.talk_requests_for_this_line });
  await finish(sc);
  if (refusedAt) await forwardedForProbe(sc.learner);
}

// Is the guest counted by a header the visitor can set? Same request twice: without and with a made-up
// X-Forwarded-For (203.0.113.7, an address reserved for documentation). Refused both times = the header is not trusted.
async function forwardedForProbe(learner) {
  await sleep(61_000);                 // clear the per-minute window first
  const ask = async (headers) => {
    const r = await fetch(`${PUBLIC}/api/talk`, { method: "POST", headers: { "Content-Type": "application/json", ...headers },
      body: JSON.stringify({ learner_id: learner, scene_id: "coffee", conversation: [] }) });
    if (r.status === 200) gpuTurns++;
    const body = await r.json().catch(() => null);
    return { status: r.status, limit: body?.limit, line: body?.line };
  };
  const plain = await ask({});
  const forged = await ask({ "X-Forwarded-For": "203.0.113.7" });
  const sc = { name: "B-xff-probe", t0: Date.now(), page: { evaluate: async () => {}, screenshot: async () => {} } };
  log(`\n=== B-xff-probe ===\nwithout header: ${JSON.stringify(plain)}\nwith X-Forwarded-For 203.0.113.7: ${JSON.stringify(forged)}`);
  await check(sc, "a made-up X-Forwarded-For does not reset the guest count", plain.status === 429 && forged.status === 429,
              { without_header: plain, with_forged_header: forged });
}

const SCENARIOS = {
  "1-en-zh": (b) => conversation(b, { name: "1-en-zh", suffix: "zh", pair: "en-zh", lang: "en",
    title: "Scenario 1: an English speaker learns Chinese (local site, real GPU)",
    option: "English → 中文 (learning Chinese)", welcome: "Order a coffee in Chinese",
    words: "你好\n谢谢\n我要一杯拿铁\n多少钱\n再见", lines: ["你好！", "我要一杯拿铁。", "多少钱？", "谢谢！"],
    extra: ["好的。", "我要一点糖。"], goodbye: "再见！" }),
  "1b-en-zh-few-words": (b) => conversation(b, { name: "1b-en-zh-few-words", suffix: "zh1", pair: "en-zh", lang: "en",
    title: "Scenario 1b: English speaker, Chinese partner, knows only 你好 (so new words show up)",
    option: "English → 中文 (learning Chinese)", welcome: "Order a coffee in Chinese",
    words: "你好", lines: ["我要一杯拿铁。"], extra: ["好的。", "谢谢！"], goodbye: "再见！" }),
  "2-zh-en": (b) => conversation(b, { name: "2-zh-en", suffix: "en", pair: "zh-en", lang: "zh-CN",
    title: "Scenario 2: a Chinese speaker learns English (local site, real GPU)",
    option: "中文 → English（我在学英语）", welcome: "用英语点一杯咖啡",
    words: "hello\nhi\nthank you\nhow much is it\nI want a latte please\nbye", lines: ["Hi!", "I want a latte, please.",
    "How much is it?", "Thank you!"], extra: ["Okay.", "Some milk, please."], goodbye: "Bye!" }),
  "3-busy": busy, "4-limit": dailyLimit, "5-speech": speech, "6-zh-word": chineseMark, "C-login": loginMenu, "B-public": publicGuest,
  "7-voice-en": (b) => voice(b, { name: "7-voice-en", suffix: "ven", language: "en",
    title: "Scenario 7: the partner speaks English in the open-model voice (real scene GPU + voice GPU)",
    option: "中文 → English（我在学英语）", words: "hello\nhi\nthank you\nhow much is it\nI want a latte please\nbye",
    lines: ["I want a latte, please."] }),
  "7-voice-zh": (b) => voice(b, { name: "7-voice-zh", suffix: "vzh", language: "zh",
    title: "Scenario 7b: the partner speaks Chinese in the open-model voice (real scene GPU + voice GPU)",
    option: "English → 中文 (learning Chinese)", words: "你好\n谢谢\n我要一杯拿铁\n多少钱\n再见", lines: ["我要一杯拿铁。"] }),
  "8-voice-refused": (b) => voiceFallback(b, { name: "8-voice-refused", suffix: "vref", kind: "refused",
    title: "Scenario 8: /api/speak refused (429): the browser's voice speaks the line" }),
  "8-voice-slow": (b) => voiceFallback(b, { name: "8-voice-slow", suffix: "vslow", kind: "slow",
    title: "Scenario 8b: the voice GPU is waking (no sound in 1.5 s): the browser's voice speaks the line" }),
};

(async () => {
  const names = process.argv.slice(2).length ? process.argv.slice(2) : Object.keys(SCENARIOS);
  const browser = await chromium.launch({ executablePath: CHROME, headless: true, slowMo: 200 });
  for (const name of names) {
    try { await SCENARIOS[name](browser); }
    catch (e) { results.push({ scenario: name, check: "scenario ran to the end", result: "FAIL", evidence: e.message });
                log(`FAIL [${name}] scenario crashed: ${e.stack}`);
                if (current?.context?.pages().length) await finish(current).catch(() => {}); }
    current = null;
  }
  await browser.close();
  log(`\nreal partner lines from the GPU (/talk 200s): ${gpuTurns}`);
  fs.writeFileSync(path.join(OUT, `results-${STAMP}.json`), JSON.stringify({ stamp: STAMP, gpuTurns, results }, null, 2));
  log(`results: ${path.join(OUT, `results-${STAMP}.json`)}`);
})();
