// turn.test.mjs - the page's one-request spoken turn (web/static/speak/turn.js): the body it sends and how it reads the
// answer (JSON lines, then audio). Run: node --test tests/js/turn.test.mjs (tests/test_speak_js.py runs it with pytest
// and sends the body it writes to the API's own /turn route).
import assert from "node:assert/strict";
import { writeFileSync } from "node:fs";
import test from "node:test";
import { encodeWav } from "../../web/static/speak/record.js";
import { TURN_TYPE, lineReader, turnBody } from "../../web/static/speak/turn.js";

function readerOf(chunks) {
  const queue = chunks.map((c) => (typeof c === "string" ? new TextEncoder().encode(c) : c));
  return { read: async () => (queue.length ? { done: false, value: queue.shift() } : { done: true }),
           cancel: async () => { queue.length = 0; } };
}

test("JSON lines split anywhere are read whole, and the audio after them is handed on untouched", async () => {
  const audio = Uint8Array.from([1, 2, 3, 4, 10, 10, 5]);         // PCM may contain newline bytes
  const tail = new Uint8Array([...new TextEncoder().encode('ull, "why": "x"}\n'), ...audio.slice(0, 3)]);
  const { line, rest } = lineReader(readerOf(['{"heard": "你好', '"}\n{"turn": {"line": "Hi."}}\n{"audio": n', tail,
                                              audio.slice(3)]));
  assert.deepEqual(await line(), { heard: "你好" });
  assert.deepEqual(await line(), { turn: { line: "Hi." } });
  assert.deepEqual(await line(), { audio: null, why: "x" });
  const got = [];
  for (;;) { const { done, value } = await rest.read(); if (done) break; got.push(...value); }
  assert.deepEqual(got, [...audio]);
});

test("a stream that ends early gives null, not a hang", async () => {
  const { line } = lineReader(readerOf(['{"heard": "hi"}\n']));
  assert.deepEqual(await line(), { heard: "hi" });
  assert.equal(await line(), null);
});

test("the body is one JSON line, then the WAV", async () => {
  const wav = encodeWav(new Float32Array(16000 * 2).fill(0.1));
  const conversation = [{ who: "partner", text: "Hi! What would you like?" }];
  const blob = turnBody(conversation, "coffee", new Blob([wav]));
  assert.equal(blob.type, TURN_TYPE);
  const bytes = new Uint8Array(await blob.arrayBuffer());
  const at = bytes.indexOf(10);
  assert.deepEqual(JSON.parse(new TextDecoder().decode(bytes.subarray(0, at))), { scene_id: "coffee", conversation });
  assert.deepEqual(bytes.subarray(at + 1), wav);
  if (process.env.TURN_OUT) writeFileSync(process.env.TURN_OUT, bytes);
});
