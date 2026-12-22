/**
 * speechTiming.ts - word times for the mouth when the server sends none (this app speaks with the browser's
 * speechSynthesis, which gives no word times up front).
 *
 *   estimatedWords(text, rate) -> TimedWord[]        the whole line, spread over an estimated duration
 *   wordsAt(text, charIndex, charLength, start, rate) the word a speechSynthesis "boundary" event points at, from `start`
 *   lineSeconds(words) -> number                     when the last word ends
 *
 * English: one TimedWord per word (mouthTimeline.ts guesses poses from its spelling). Chinese: one per character, each
 * given a made-up consonant + vowel (mouthTimeline.ts's spelling guess only knows a-z, so a bare 汉字 would not move the
 * mouth). The durations are rough guesses at a normal speaking speed, not measurements: tune SECONDS_* if the mouth runs
 * ahead of or behind the voice.
 */
import type { TimedWord } from "./mouthTimeline";

const SECONDS_WORD = 0.10;        // + SECONDS_LETTER per letter, for one English word at rate 1
const SECONDS_LETTER = 0.055;
const SECONDS_HANZI = 0.21;       // one Chinese character at rate 1 (~4.8 a second)
const SECONDS_COMMA = 0.22;       // a pause at , ; : 、 ，
const SECONDS_STOP = 0.35;        // a pause at . ! ? 。 ！ ？
const GAP = 0.03;                 // between words: under mouthTimeline's 60 ms, so the mouth does not shut between words

const HANZI = /[\u3400-\u9fff\uf900-\ufaff]/;
const PIECE = /[\u3400-\u9fff\uf900-\ufaff]|[A-Za-z0-9'\u2019]+|[.!?。！？]|[,;:，；：、]/g;
const WORD_AT = /[\u3400-\u9fff\uf900-\ufaff]+|[A-Za-z0-9'\u2019]+/y;

// Made-up sounds for a Chinese character (IPA keys mouthTimeline.ts knows), picked from its code so a line looks varied.
const CONSONANTS = ["m", "b", "t", "n", "l", "s", "ʃ", "k", "h", "w", "j", "f", "d", "tʃ"];
const VOWELS = ["a", "i", "u", "ə", "o", "e", "aɪ", "aʊ", "ɛ"];

function hanziSounds(char: string): string[] {
  const code = char.codePointAt(0) ?? 0;
  return [CONSONANTS[code % CONSONANTS.length], VOWELS[Math.floor(code / 7) % VOWELS.length]];
}

function wordSeconds(word: string, rate: number): number {
  return (SECONDS_WORD + SECONDS_LETTER * word.length) / rate;
}

// One spoken token (an English word, or a run of 汉字) as timed words starting at `start`.
function tokenWords(token: string, start: number, rate: number): TimedWord[] {
  if (!HANZI.test(token)) {
    return [{ word: token, start, end: start + wordSeconds(token, rate) }];
  }
  const out: TimedWord[] = [];
  let t = start;
  for (const char of token) {
    const end = t + SECONDS_HANZI / rate;
    out.push({ word: char, start: t, end: end - GAP / rate, sounds: hanziSounds(char) });
    t = end;
  }
  return out;
}

export function estimatedWords(text: string, rate: number): TimedWord[] {
  const words: TimedWord[] = [];
  let t = 0.05;
  for (const match of text.matchAll(PIECE)) {
    const piece = match[0];
    if (/^[.!?。！？,;:，；：、]$/.test(piece)) {
      // Punctuation: a pause, and "!" / "?" go on the word before (mouthTimeline nods and lifts the brows for them).
      if (words.length > 0 && /[!?！？]/.test(piece)) {
        words[words.length - 1].word = words[words.length - 1].word + "!";
      }
      t = t + (/[,;:，；：、]/.test(piece) ? SECONDS_COMMA : SECONDS_STOP) / rate;
      continue;
    }
    for (const word of tokenWords(piece, t, rate)) {
      words.push(word);
      t = word.end + GAP / rate;
    }
  }
  return words;
}

export function wordsAt(text: string, charIndex: number, charLength: number, start: number, rate: number): TimedWord[] {
  let token = "";
  if (charLength > 0) {
    token = text.slice(charIndex, charIndex + charLength);
  } else {
    WORD_AT.lastIndex = charIndex;
    const found = WORD_AT.exec(text);
    token = found === null ? "" : found[0];
  }
  token = token.trim();
  if (token === "") {
    return [];
  }
  const words = tokenWords(token, start, rate);
  const next = text.slice(charIndex + token.length, charIndex + token.length + 2);
  if (/[!?！？]/.test(next)) {
    words[words.length - 1].word = words[words.length - 1].word + "!";
  }
  return words;
}

export function lineSeconds(words: TimedWord[]): number {
  return words.length === 0 ? 0 : words[words.length - 1].end;
}
