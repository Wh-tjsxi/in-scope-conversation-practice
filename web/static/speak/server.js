// server.js - transcribe(audioBlob, language) on OUR GPU: POST /api/learners/{id}/hear (the website checks the owner
// and the limits; the scene API runs Whisper with vLLM, scene_practice/hearing.py). The audio is sent once, never kept.
//
//   serverTranscriber({learner: () => id, region: () => "us"|"eu"|"ap", onWait}) -> {name: "server", transcribe}
//   transcribe(wavBlob, "en" | "zh") -> Promise<string>     rejects with Error(detail), .status and .limit set
//   onWait() runs while speech recognition is still starting (503) or the server is busy (429 with a short wait).
const RETRIES = 10;

export function serverTranscriber({ learner, region = () => "", onWait = () => {} }) {
  async function transcribe(audioBlob, language) {
    for (let tries = 0; ; tries++) {
      const answer = await fetch(`/api/learners/${encodeURIComponent(learner())}/hear?language=${language}`, {
        method: "POST", headers: { "Content-Type": "audio/wav", "X-Scene-Region": region() }, body: audioBlob });
      const wait = Number(answer.headers.get("Retry-After")) || 0;
      if ((answer.status === 503 || (answer.status === 429 && wait <= 5)) && tries < RETRIES) {
        onWait();
        await new Promise((done) => setTimeout(done, Math.min(3, Math.max(0.5, wait)) * 1000));
        continue;
      }
      const data = await answer.json().catch(() => ({}));
      if (!answer.ok) {
        throw Object.assign(new Error(typeof data.detail === "string" ? data.detail : `the server answered ${answer.status}`),
                            { status: answer.status, limit: data.limit });
      }
      return (data.text || "").trim();
    }
  }
  return { name: "server", transcribe };
}
