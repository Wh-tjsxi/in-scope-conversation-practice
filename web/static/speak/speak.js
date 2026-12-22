// speak.js - speaking for the practice page: record (record.js), then transcribe(audioBlob, language) -> text by ONE
// of two interchangeable implementations, picked by one setting:
//   "server" (default): Whisper on our GPU via vLLM (server.js; founder, 2026-12-22)
//   "device": Whisper inside the browser, no audio uploaded (device.js, the earlier /mic/ module)
// The setting: ?speech=device in the address (kept for this browser), or localStorage "speech".
export { MAX_SECONDS, recordingUnsupported, startRecording } from "./record.js";
import { deviceTranscriber } from "./device.js";
import { serverTranscriber } from "./server.js";

export function speechSetting() {
  const asked = new URLSearchParams(location.search).get("speech");
  if (asked === "server" || asked === "device") localStorage.setItem("speech", asked);
  return localStorage.getItem("speech") === "device" ? "device" : "server";
}

export function makeTranscriber(setting, options) {
  return setting === "device" ? deviceTranscriber(options) : serverTranscriber(options);
}
