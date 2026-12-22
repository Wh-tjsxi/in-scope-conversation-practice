// device.js - transcribe(audioBlob, language) INSIDE the browser (the earlier on-device Whisper, /mic/mic.js): no audio
// leaves the device; the model (~80 MB) downloads on first use. Chosen with the "speech" setting (speak.js).
//
//   deviceTranscriber({onLoading}) -> {name: "device", transcribe}
//   transcribe(wavBlob, "en" | "zh") -> Promise<string>      onLoading({loaded, total}) while the model downloads
export function deviceTranscriber({ onLoading = () => {} } = {}) {
  let mic = null;
  async function transcribe(audioBlob, language) {
    if (!mic) {
      const { createMic } = await import("/mic/mic.js");
      mic = createMic((status) => { if (status.kind === "loading" && status.total) onLoading(status); });
    }
    // The blob is record.js's WAV: 44-byte header, then 16 kHz mono 16-bit samples.
    const pcm = new DataView(await audioBlob.arrayBuffer(), 44);
    const audio = new Float32Array(Math.floor(pcm.byteLength / 2));
    for (let i = 0; i < audio.length; i++) audio[i] = pcm.getInt16(i * 2, true) / 32768;
    const { text } = await mic.transcribe(audio, language === "zh" ? "chinese" : "english");
    return (text || "").trim();
  }
  return { name: "device", transcribe };
}
