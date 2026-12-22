// record.test.mjs - the page's resampler and WAV packer (web/static/speak/record.js). Run: node --test tests/js/record.test.mjs
// (tests/test_speak_js.py runs it with pytest, and feeds the WAV it writes to the server's own check).
import assert from "node:assert/strict";
import { writeFileSync } from "node:fs";
import test from "node:test";
import { encodeWav, resample } from "../../web/static/speak/record.js";

const tone = (rate, seconds, hz) => Float32Array.from({ length: rate * seconds }, (_, i) => 0.5 * Math.sin(2 * Math.PI * hz * i / rate));

test("48 kHz and 44.1 kHz become 16 kHz with the same length in time", () => {
  assert.equal(resample(tone(48000, 2, 440), 48000).length, 32000);
  assert.equal(resample(tone(44100, 2, 440), 44100).length, 32000);
  assert.equal(resample(tone(8000, 2, 440), 8000).length, 32000);
  assert.equal(resample(tone(16000, 1, 440), 16000).length, 16000);
});

test("speech-band tones keep their level; tones above 8 kHz are damped (no fold-back)", () => {
  const rms = (x) => Math.sqrt(x.reduce((a, v) => a + v * v, 0) / x.length);
  assert.ok(Math.abs(rms(resample(tone(48000, 1, 300), 48000)) - rms(tone(16000, 1, 300))) < 0.01);
  assert.ok(rms(resample(tone(48000, 1, 15000), 48000)) < 0.15);        // was 0.35 before: damped, not aliased at full level
});

test("the WAV is 16 kHz mono 16-bit PCM with the right sizes and clipped samples", () => {
  const wav = encodeWav(Float32Array.from([0, 1, -1, 2, -2, 0.5]));
  const view = new DataView(wav.buffer);
  assert.equal(String.fromCharCode(...wav.slice(0, 4)), "RIFF");
  assert.equal(String.fromCharCode(...wav.slice(8, 16)), "WAVEfmt ");
  assert.deepEqual([view.getUint16(20, true), view.getUint16(22, true), view.getUint32(24, true), view.getUint16(34, true)],
                   [1, 1, 16000, 16]);
  assert.equal(view.getUint32(40, true), 12);
  assert.deepEqual([0, 1, 2, 3, 4, 5].map((i) => view.getInt16(44 + i * 2, true)), [0, 32767, -32768, 32767, -32768, 16383]);
  if (process.env.WAV_OUT) writeFileSync(process.env.WAV_OUT, encodeWav(resample(tone(48000, 2, 300), 48000)));
});
