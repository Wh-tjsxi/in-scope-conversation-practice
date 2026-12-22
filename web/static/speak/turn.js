// turn.js - a whole SPOKEN turn in ONE request: POST /api/learners/{id}/turn with the clip and the conversation so far.
// The scene GPU hears it, answers with the same checked line /talk gives, and asks the voice GPU itself, so the page
// makes one round trip instead of three (/hear, /talk, /speak). The answer streams: JSON lines, then the voice as PCM:
//   {"heard": text, ...}                     the learner's line, as soon as it is heard ("" = nothing heard: the end)
//   {"turn": {...as /talk...}} | {"error": {status, detail}}
//   {"audio": {rate, ...}} | {"audio": null, "why": "off" | "slow" | "warming" | "error"}
//   ...raw PCM (s16le, mono) to the end
//
//   spokenTurn({learner, region, sceneId, conversation, wav, signal, onHeard, onWait})
//     -> {heard, turn, audio: {reader, rate} | null, why, times}   onHeard(text) runs as soon as the line is heard.
//     rejects with Error(detail), .status set (404/405: this site has no spoken turns: use /hear + /talk instead).
//   turnBody(conversation, sceneId, wavBytes) -> Blob             (pure, tested)
//   lineReader(reader) -> {line(): Promise<object|null>, rest: {read()}}   (pure, tested)
export const TURN_TYPE = "application/x-scene-turn";
const RETRIES = 10;

export function turnBody(conversation, sceneId, wav) {
  return new Blob([JSON.stringify({ scene_id: sceneId, conversation }) + "\n", wav], { type: TURN_TYPE });
}

// JSON lines off the front of a byte stream; `rest` reads what follows the last line taken (the audio).
export function lineReader(reader) {
  let buffer = new Uint8Array(0);
  const decoder = new TextDecoder();
  async function line() {
    for (;;) {
      const at = buffer.indexOf(10);
      if (at >= 0) {
        const text = decoder.decode(buffer.subarray(0, at));
        buffer = buffer.slice(at + 1);
        return JSON.parse(text);
      }
      const { done, value } = await reader.read();
      if (done) return null;
      const joined = new Uint8Array(buffer.length + value.length);
      joined.set(buffer); joined.set(value, buffer.length);
      buffer = joined;
    }
  }
  const rest = {
    read() {
      if (buffer.length) { const value = buffer; buffer = new Uint8Array(0); return Promise.resolve({ done: false, value }); }
      return reader.read();
    },
    cancel(reason) { return reader.cancel(reason); },
  };
  return { line, rest };
}

export async function spokenTurn({ learner, region = "", sceneId, conversation, wav, signal, onHeard = () => {},
                                   onWait = () => {} }) {
  const body = turnBody(conversation, sceneId, wav);
  const times = { sent: Date.now() };
  let answer;
  for (let tries = 0; ; tries++) {
    answer = await fetch(`/api/learners/${encodeURIComponent(learner)}/turn`, {
      method: "POST", headers: { "Content-Type": TURN_TYPE, "X-Scene-Region": region }, body, signal });
    const wait = Number(answer.headers.get("Retry-After")) || 0;
    if ((answer.status === 503 || (answer.status === 429 && wait <= 5)) && tries < RETRIES) {
      onWait();
      await new Promise((done) => setTimeout(done, Math.min(3, Math.max(0.5, wait)) * 1000));
      continue;
    }
    break;
  }
  if (!answer.ok || !answer.body) {
    const data = await answer.json().catch(() => ({}));
    throw Object.assign(new Error(typeof data.detail === "string" ? data.detail : `the server answered ${answer.status}`),
                        { status: answer.status, limit: data.limit });
  }
  times.headers = Date.now();
  const { line, rest } = lineReader(answer.body.getReader());
  const heard = await line();
  times.heard = Date.now();
  if (!heard || typeof heard.heard !== "string") throw Object.assign(new Error("the server's answer broke off"), { status: 502 });
  onHeard(heard.heard);
  const result = { heard: heard.heard, hearing: heard, turn: null, audio: null, why: null, times };
  if (!heard.heard) return result;
  const said = await line();
  times.turn = Date.now();
  if (!said || said.error) {
    const problem = said && said.error;
    throw Object.assign(new Error(problem ? problem.detail : "the server's answer broke off"), { status: problem ? problem.status : 502 });
  }
  result.turn = said.turn;
  const voice = await line().catch(() => null);
  times.audio = Date.now();
  result.voice = voice && voice.audio;
  if (voice && voice.audio) result.audio = { reader: rest, rate: voice.audio.rate };
  else { result.why = (voice && voice.why) || "error"; rest.cancel().catch(() => {}); }
  return result;
}
