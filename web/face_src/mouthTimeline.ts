/**
 * mouthTimeline.ts - a spoken line's words (times and sounds) turned into the companion's mouth poses over time, plus
 * the nods and brow lifts of stressed words (design 7.05.04, approved by the founder 2026-11-05).
 *
 * WHAT
 *   POSES, PoseName              the mouth poses as numbers (width, opening, rounding, teeth, tongue, press, tuck)
 *   buildTimeline(words) -> Timeline   keyframes {t, pose, sound}, nod times, brow-lift times
 *   keyAt(timeline, t) -> Keyframe     the pose at time t in the line (seconds from the line's start)
 *   poseNumbers(name) -> PoseNumbers   a pose's full set of numbers (missing ones 0, width 1, tongue resting)
 *
 * WHY
 *   The server sends each word's real time (Whisper) and sounds (espeak-ng, voice/word_sounds.py); this turns them into
 *   福宝's sound-by-sound poses (lipsync/mouth_sounds.html), scaled down for the companions' anime faces. Copied from the
 *   approved prototype (scratchpad face_rig/rig_template.html, buildTimeline), so the mouth moves as approved.
 *
 * HOW
 *   Pure: no screen, no sound. A word's time is shared between its poses by weight (vowels longer, glides shorter).
 *   A word without sounds (an older clip, a failure on the server) falls back to a rough spelling guess.
 *   Unit tests: frontend/tests/companions/mouthTimeline.test.ts (npm run test).
 */

export type PoseName = "rest" | "mbp" | "fv" | "th" | "tdn" | "l" | "sz" | "sh" | "r" | "w" | "kg" | "h" | "ee" | "ih" |
  "eh" | "ae" | "ah" | "uh" | "aw" | "oo" | "er";

// One word as the server sends it in a "timing" frame (sounds may be missing on an older clip).
export interface TimedWord {
  word: string;
  start: number;       // seconds from the line's start
  end: number;
  sounds?: string[];   // IPA, e.g. ["n", "oʊ"]
}

export interface Keyframe {
  t: number;
  pose: PoseName;
  sound: string;
}

export interface Timeline {
  keys: Keyframe[];
  nods: number[];      // start times of words that nod
  lifts: number[];     // start times of words that lift the brows
}

// A pose's numbers. w = width (1 = the resting mouth), open = 0..1 of the largest opening, round = lips pushed round,
// press = lips pressed (m/b/p), tuck = lower lip under the top teeth (f/v), teeth / lowTeeth = the upper / lower teeth
// band's share of the opening, teethSize = a size multiplier, tongue = its size, tongueY = its height (0 low .. 1 tip
// raised), tip = tongue tip out (th).
export interface PoseNumbers {
  w: number;
  open: number;
  round: number;
  teeth: number;
  lowTeeth: number;
  teethSize: number;
  tongue: number;
  tongueY: number;
  tip: number;
  press: number;
  tuck: number;
}

type PoseInput = Partial<PoseNumbers>;

export const POSES: Record<PoseName, PoseInput> = {
  rest: { w: 1 },
  mbp: { w: 0.97, press: 1 },
  fv: { w: 0.95, open: 0.24, teeth: 0.78, tuck: 1 },
  th: { w: 0.95, open: 0.4, teeth: 0.26, tongueY: 0.55, tip: 1 },
  tdn: { w: 0.95, open: 0.32, teeth: 0.28, lowTeeth: 0.16, tongueY: 1 },
  l: { w: 0.92, open: 0.45, teeth: 0.16, tongueY: 1 },
  sz: { w: 1.0, open: 0.22, teeth: 0.36, lowTeeth: 0.26, tongueY: 0.4 },
  sh: { w: 0.8, open: 0.32, round: 0.6, teeth: 0.26, lowTeeth: 0.12, tongueY: 0.4 },
  r: { w: 0.8, open: 0.3, round: 0.5, teeth: 0.12, tongueY: 0.35 },
  w: { w: 0.7, open: 0.22, round: 1 },
  kg: { w: 0.92, open: 0.38, teeth: 0.16, tongueY: 0.3 },
  h: { w: 0.92, open: 0.5, teeth: 0.18, tongueY: 0.1 },
  ee: { w: 1.06, open: 0.3, teeth: 0.4, lowTeeth: 0.22, tongueY: 0.3 },
  ih: { w: 1.0, open: 0.34, teeth: 0.32, lowTeeth: 0.16, tongueY: 0.3 },
  eh: { w: 0.97, open: 0.45, teeth: 0.25, tongueY: 0.25 },
  ae: { w: 1.04, open: 0.62, teeth: 0.24, lowTeeth: 0.12, tongueY: 0.2 },
  ah: { w: 0.95, open: 0.85, teeth: 0.22, tongueY: 0 },
  uh: { w: 0.85, open: 0.38, teeth: 0.2, tongueY: 0.25 },
  aw: { w: 0.78, open: 0.6, round: 0.7, teeth: 0.12, tongueY: 0 },
  oo: { w: 0.7, open: 0.28, round: 1 },
  er: { w: 0.82, open: 0.36, round: 0.4, teeth: 0.12, tongueY: 0.35 },
};

export const POSE_KEYS: (keyof PoseNumbers)[] = ["w", "open", "round", "teeth", "lowTeeth", "teethSize", "tongue",
  "tongueY", "tip", "press", "tuck"];

const VOWEL_POSES: PoseName[] = ["ee", "ih", "eh", "ae", "ah", "uh", "aw", "oo", "er"];

// An IPA sound -> its poses (a two-part vowel like "aɪ" gets two).
const SOUND_POSES: Record<string, PoseName[]> = {
  p: ["mbp"], b: ["mbp"], m: ["mbp"], f: ["fv"], v: ["fv"], "θ": ["th"], "ð": ["th"],
  t: ["tdn"], d: ["tdn"], n: ["tdn"], "ɾ": ["tdn"], l: ["l"], s: ["sz"], z: ["sz"],
  "ʃ": ["sh"], "ʒ": ["sh"], "tʃ": ["sh"], "dʒ": ["sh"], "ɹ": ["r"], r: ["r"], w: ["w"], j: ["ee"],
  k: ["kg"], "ɡ": ["kg"], g: ["kg"], "ŋ": ["kg"], h: ["h"], "ʔ": [],
  i: ["ee"], "ɪ": ["ih"], "ᵻ": ["ih"], "ɛ": ["eh"], e: ["eh"], "æ": ["ae"], "ɑ": ["ah"], a: ["ah"],
  "ʌ": ["uh"], "ə": ["uh"], "ɐ": ["uh"], "ɔ": ["aw"], o: ["aw"], u: ["oo"], "ʊ": ["uh"],
  "ɜ": ["er"], "ɝ": ["er"], "ɚ": ["er"],
  "oʊ": ["aw", "oo"], "aɪ": ["ah", "ee"], "aʊ": ["ah", "oo"], "eɪ": ["eh", "ee"], "ɔɪ": ["aw", "ee"],
  "ʊɹ": ["uh", "r"], "ɪɹ": ["ih", "r"], "ɛɹ": ["eh", "r"], "ɑɹ": ["ah", "r"], "ɔɹ": ["aw", "r"], "əl": ["uh", "l"],
};

// The spelling fallback, only for a word with no sounds.
const LETTER_POSES: Record<string, PoseName> = {
  a: "ae", e: "eh", i: "ih", y: "ee", o: "aw", u: "uh", m: "mbp", b: "mbp", p: "mbp", f: "fv", v: "fv", w: "w",
  s: "sz", z: "sz", t: "tdn", d: "tdn", n: "tdn", c: "kg", j: "sh", x: "sz", l: "l", r: "r", k: "kg", g: "kg",
  h: "h", q: "kg",
};

// A sound's poses: exact, else without length or stress marks, else its first letter, else a neutral "uh".
function soundPoses(sound: string): PoseName[] {
  const exact = SOUND_POSES[sound];
  if (exact !== undefined) {
    return exact;
  }
  const bare = sound.replace(/[ːˈˌ]/g, "");
  const withoutMarks = SOUND_POSES[bare];
  if (withoutMarks !== undefined) {
    return withoutMarks;
  }
  const first = SOUND_POSES[bare.charAt(0)];
  if (first !== undefined) {
    return first;
  }
  return ["uh"];
}

interface Piece {
  pose: PoseName;
  sound: string;
  weight: number;
}

// One word -> its poses with weights: vowels get more time, glides (y, w) less.
function wordPieces(word: TimedWord): Piece[] {
  const pieces: Piece[] = [];
  let fromSounds = true;
  let sounds: string[] = [];
  if (word.sounds !== undefined && word.sounds.length > 0) {
    sounds = word.sounds;
  } else {
    fromSounds = false;
    sounds = word.word.toLowerCase().replace(/[^a-z]/g, "").split("");
  }
  for (const sound of sounds) {
    let poses: PoseName[] = [];
    if (fromSounds) {
      poses = soundPoses(sound);
    } else {
      const letterPose = LETTER_POSES[sound];
      if (letterPose !== undefined) {
        poses = [letterPose];
      }
    }
    for (const pose of poses) {
      let weight = 1;
      if (VOWEL_POSES.includes(pose)) {
        weight = 1.6;
      }
      if (sound === "j" || sound === "w") {
        weight = 0.7;
      }
      pieces.push({ pose, sound, weight });
    }
  }
  return pieces;
}

export function buildTimeline(words: TimedWord[]): Timeline {
  const keys: Keyframe[] = [{ t: 0, pose: "rest", sound: "" }];
  const nods: number[] = [];
  const lifts: number[] = [];
  for (let n = 0; n < words.length; n++) {
    const word = words[n];
    const pieces = wordPieces(word);
    // Share the word's time out by weight.
    let total = 0;
    for (const piece of pieces) {
      total = total + piece.weight;
    }
    let t = word.start;
    for (const piece of pieces) {
      keys.push({ t, pose: piece.pose, sound: piece.sound });
      t = t + (word.end - word.start) * piece.weight / total;
    }
    // Ease closed between words (a gap over 60 ms) and at the end.
    let closes = true;
    if (n + 1 < words.length && words[n + 1].start - word.end <= 0.06) {
      closes = false;
    }
    if (closes) {
      keys.push({ t: word.end, pose: "rest", sound: "" });
    }
    // Stress: a long word or "!" / "?" nods; "!" / "?" also lifts the brows.
    const letters = word.word.replace(/[^A-Za-z]/g, "");
    const emphatic = /[!?]/.test(word.word);
    if (letters.length >= 5 || emphatic) {
      nods.push(word.start);
    }
    if (emphatic) {
      lifts.push(word.start);
    }
  }
  return { keys, nods, lifts };
}

export function keyAt(timeline: Timeline, t: number): Keyframe {
  let found = timeline.keys[0];
  for (const key of timeline.keys) {
    if (key.t <= t) {
      found = key;
    }
  }
  return found;
}

export function poseNumbers(name: PoseName): PoseNumbers {
  const pose = POSES[name];
  const out: PoseNumbers = { w: 1, open: 0, round: 0, teeth: 0, lowTeeth: 0, teethSize: 1, tongue: 1, tongueY: 0.15,
    tip: 0, press: 0, tuck: 0 };
  for (const key of POSE_KEYS) {
    const value = pose[key];
    if (value !== undefined) {
      out[key] = value;
    }
  }
  // The tongue is always there, and the teeth at their size; only the poses' own numbers change them.
  out.tongue = 1;
  out.teethSize = 1;
  return out;
}
