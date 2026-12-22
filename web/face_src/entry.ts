/**
 * entry.ts - the partner's animated face for web/static/index.html, bundled with pixi.js into web/static/face/face.js.
 *
 * REBUILD (from the repo root; needs Node, downloads the pinned esbuild 0.24.2 and pixi.js 7.4.2 once):
 *   cd web/face_src && npm install && npx esbuild entry.ts --bundle --format=esm --minify --target=es2020 --outfile=../static/face/face.js
 *
 * WHAT
 *   startPartnerFace(stage, {root, face, background}) -> PartnerFace   fills `stage` (a hidden div) with the café
 *       background and the face, then shows it. Throws (and leaves the page as it was) if the art cannot be loaded.
 *   PartnerFace.speak(text, utterance | null)   the partner says a line: the mouth follows the speechSynthesis utterance
 *       (its word "boundary" events, else estimated times), or, with speech off (null), estimated times for the bubble.
 *   PartnerFace.wait(on)        the learner has sent a line and the reply is not here yet: listening/thinking look
 *   PartnerFace.setTalking(on)  near (speaking) or further away (listening) camera, without a line
 *   PartnerFace.setCalm(calm)   the rig's reduced motion (no sway, breathing or nods; blinks and mouth stay)
 *   PartnerFace.destroy()
 *   createFace(host, root, face, onSlow) -> FaceRig   the bare rig in `host`, for other pages
 *
 * HOW
 *   faceRig.ts, mouthTimeline.ts and frameMeter.ts are copied unchanged from the old app (approved rig, 2026-11-05);
 *   companionApi.ts and faceSupport.ts are small stand-ins with the same exports. No WebGL, Save-Data, reduced motion,
 *   or a phone too slow for the rig (faceRig's own onSlow rule): the still picture instead. The rig draws only while
 *   the stage is on screen and the page is shown.
 */
import { packUrl, setPackRoot, type FacePack } from "./companionApi";
import { reducedMotion, savingData, webglAvailable } from "./faceSupport";
import { makeFaceRig, type FaceRig } from "./faceRig";
import type { TimedWord } from "./mouthTimeline";
import { estimatedWords, lineSeconds, wordsAt } from "./speechTiming";

export type { FaceRig } from "./faceRig";

const NO_BOUNDARY_MS = 300;      // no word event this soon after the voice starts: estimated times instead
const NO_START_MS = 1500;        // the voice never started (blocked, no voice installed): animate the bubble anyway
const SPEECH_OFF_RATE = 0.9;     // the page speaks at rate 0.9; the same pace when speech is off

const STYLE = `
.pf-stage{position:relative;aspect-ratio:1/1.02;border-radius:14px;overflow:hidden;margin:4px 0 2px;background:#e9d6bf}
.pf-bg{position:absolute;inset:0;background:32% center/cover no-repeat;transform:scale(1);transform-origin:50% 60%;
  transition:transform 1.1s cubic-bezier(.3,.6,.2,1)}
.pf-fig{position:absolute;left:50%;bottom:0;width:84%;transform:translate(-50%,6%) scale(.74);transform-origin:50% 100%;
  transition:transform 1.1s cubic-bezier(.3,.6,.2,1);filter:drop-shadow(0 6px 14px rgba(50,25,8,.22));
  -webkit-mask-image:linear-gradient(180deg,#000 80%,transparent);mask-image:linear-gradient(180deg,#000 80%,transparent)}
.pf-fig canvas,.pf-fig img{display:block;width:100%;height:auto}
.pf-stage[data-state=speaking] .pf-bg{transform:scale(1.1)}
.pf-stage[data-state=speaking] .pf-fig{transform:translate(-50%,10%) scale(1)}
.pf-think{position:absolute;right:16%;top:14%;display:flex;gap:5px;padding:7px 10px;border-radius:14px;background:#fffe;
  opacity:0;transition:opacity .25s}
.pf-think i{width:7px;height:7px;border-radius:50%;background:#7a6556;animation:pf-dot 1.2s infinite ease-in-out}
.pf-think i:nth-child(2){animation-delay:.2s}.pf-think i:nth-child(3){animation-delay:.4s}
.pf-stage[data-state=waiting] .pf-think{opacity:1}
@keyframes pf-dot{0%,80%,100%{opacity:.25}40%{opacity:1}}
.scene.has-face svg.mia{display:none}
@media (prefers-reduced-motion:reduce){.pf-bg,.pf-fig,.pf-think{transition:none}.pf-think i{animation:none;opacity:.7}}
`;

export interface PartnerFace {
  speak(text: string, utterance: SpeechSynthesisUtterance | null): void;
  wait(on: boolean): void;
  setTalking(on: boolean): void;
  setCalm(calm: boolean): void;
  destroy(): void;
}

function loadImage(url: string): Promise<HTMLImageElement> {
  return new Promise((done, fail) => {
    const picture = new Image();
    picture.onload = () => done(picture);
    picture.onerror = () => fail(new Error(`could not load ${url}`));
    picture.src = url;
  });
}

async function loadPack(face: string): Promise<FacePack> {
  const answer = await fetch(packUrl(face, "rig.json"));
  if (!answer.ok) {
    throw new Error(`face pack missing (${answer.status})`);
  }
  return (await answer.json()) as FacePack;
}

export async function createFace(host: HTMLElement, root: string, face: string, onSlow: () => void): Promise<FaceRig> {
  setPackRoot(root);
  const rig = await makeFaceRig(await loadPack(face), onSlow);
  host.appendChild(rig.view);
  return rig;
}

export async function startPartnerFace(stage: HTMLElement,
                                       opts: { root: string; face: string; background: string }): Promise<PartnerFace> {
  setPackRoot(opts.root);
  const pack = await loadPack(opts.face);
  const stillUrl = packUrl(opts.face, pack.still);
  await Promise.all([loadImage(opts.background), loadImage(stillUrl)]);

  const style = document.createElement("style");
  style.textContent = STYLE;
  document.head.appendChild(style);
  const background = document.createElement("div");
  background.className = "pf-bg";
  background.style.backgroundImage = `url("${opts.background}")`;
  const figure = document.createElement("div");
  figure.className = "pf-fig";
  const think = document.createElement("div");
  think.className = "pf-think";
  think.append(document.createElement("i"), document.createElement("i"), document.createElement("i"));
  stage.classList.add("pf-stage");
  stage.replaceChildren(background, figure, think);

  // The face: the moving rig when this device can, else the still picture.
  let rig: FaceRig | null = null;
  let onScreen = true;
  const runIfSeen = () => rig?.run(onScreen && !document.hidden);
  const watcher = new IntersectionObserver((entries) => {
    for (const entry of entries) {
      onScreen = entry.isIntersecting;
    }
    runIfSeen();
  });
  function showStill(): void {
    if (rig !== null) {
      rig.destroy();
      rig = null;
    }
    const still = document.createElement("img");
    still.src = stillUrl;
    still.alt = "";
    figure.replaceChildren(still);
  }
  if (webglAvailable() && !savingData() && !reducedMotion()) {
    try {
      // A phone too slow for the rig: the still picture (after this frame, not inside pixi's own ticker).
      rig = await makeFaceRig(pack, () => setTimeout(showStill, 0));
      figure.replaceChildren(rig.view);
      watcher.observe(stage);
      document.addEventListener("visibilitychange", runIfSeen);
      runIfSeen();
    } catch {
      showStill();
    }
  } else {
    showStill();
  }

  // Speaking, waiting or listening: the camera and the thinking dots.
  let speaking = false;
  let waiting = false;
  function setState(): void {
    stage.dataset.state = speaking ? "speaking" : waiting ? "waiting" : "listening";
  }
  setState();
  stage.hidden = false;
  stage.closest(".scene")?.classList.add("has-face");

  // The line now: its number (a newer line silences an older one's events), clock start and words.
  let line = 0;
  let t0 = 0;
  let words: TimedWord[] = [];
  let timers: number[] = [];
  const clock = () => (speaking ? (performance.now() - t0) / 1000 : null);
  function setWords(next: TimedWord[]): void {
    words = next;
    rig?.say(words, clock);
  }
  function clearTimers(): void {
    for (const timer of timers) {
      clearTimeout(timer);
    }
    timers = [];
  }
  function stop(id: number): void {
    if (id !== line) {
      return;
    }
    clearTimers();
    speaking = false;
    setWords([]);
    setState();
  }
  function later(ms: number, work: () => void): void {
    timers.push(window.setTimeout(work, ms));
  }

  function speak(text: string, utterance: SpeechSynthesisUtterance | null): void {
    line = line + 1;
    const id = line;
    clearTimers();
    speaking = true;
    t0 = performance.now();
    setWords([]);
    setState();
    const rate = utterance !== null && utterance.rate > 0 ? utterance.rate : SPEECH_OFF_RATE;
    const estimate = estimatedWords(text, rate);
    // Estimated times from t0; `alone` (no voice to end it): close the mouth when they run out.
    function runEstimated(alone: boolean): void {
      if (id !== line) {
        return;
      }
      setWords(estimate);
      if (alone) {
        later(lineSeconds(estimate) * 1000 + 250, () => stop(id));
      }
    }
    if (utterance === null) {
      runEstimated(true);
      return;
    }
    let fromBoundaries = false;
    later(NO_START_MS, () => {
      t0 = performance.now();
      runEstimated(true);
    });
    utterance.addEventListener("start", () => {
      if (id !== line) {
        return;
      }
      clearTimers();
      speaking = true;
      fromBoundaries = false;
      t0 = performance.now();
      setWords([]);
      setState();
      later(NO_BOUNDARY_MS, () => {
        if (!fromBoundaries) {
          runEstimated(false);
        }
      });
      // Some voices never send "end" (a known Chrome problem on long lines): close the mouth anyway.
      later(lineSeconds(estimate) * 2000 + 5000, () => stop(id));
    });
    utterance.addEventListener("boundary", (event: SpeechSynthesisEvent) => {
      if (id !== line || !speaking || (event.name !== undefined && event.name !== "" && event.name !== "word")) {
        return;
      }
      const now = (performance.now() - t0) / 1000;
      const heard = wordsAt(text, event.charIndex, event.charLength ?? 0, now, rate);
      if (heard.length === 0) {
        return;
      }
      const next: TimedWord[] = fromBoundaries ? words.slice() : [];
      fromBoundaries = true;
      // The word before ends where this one starts, if its guessed length ran over.
      const last = next[next.length - 1];
      if (last !== undefined && last.end > now - 0.02) {
        next[next.length - 1] = { ...last, end: Math.max(last.start, now - 0.02) };
      }
      setWords(next.concat(heard));
    });
    // "end", and "error" (Chrome reports a cancelled line as an error): the mouth closes.
    utterance.addEventListener("end", () => stop(id));
    utterance.addEventListener("error", () => stop(id));
  }

  return {
    speak,
    wait(on: boolean): void {
      waiting = on;
      setState();
    },
    setTalking(on: boolean): void {
      if (!on) {
        stop(line);
        return;
      }
      speaking = true;
      setState();
    },
    setCalm(calm: boolean): void {
      rig?.setCalm(calm);
    },
    destroy(): void {
      line = line + 1;
      clearTimers();
      watcher.disconnect();
      document.removeEventListener("visibilitychange", runIfSeen);
      rig?.destroy();
      rig = null;
      stage.hidden = true;
      stage.replaceChildren();
      stage.closest(".scene")?.classList.remove("has-face");
    },
  };
}
