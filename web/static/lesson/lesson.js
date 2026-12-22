// lesson.js - a learner's lesson file -> its text, read IN the browser (the file never leaves the device).
//
//   extractText(file, {ocrLanguage, onStatus}) -> Promise<string>
//       ocrLanguage: Tesseract's name for the language being learned ("eng", "chi_sim"), used by the photo reader.
//       onStatus({stage: "loading" | "reading", pct}) while a reader downloads (first time only) or works.
//       Rejects with Error("too_big") over MAX_FILE_BYTES, Error("unsupported") for other kinds of file.
//   kindOf(file) -> "text" | "pdf" | "photo" | ""
//
// One reader per kind, each in its own module with the same shape (read(file, options) -> text), loaded only when a
// file of that kind is picked. To replace a reader, point READERS at another module.
export const MAX_FILE_BYTES = 10 * 1024 * 1024;

const READERS = {
  text: () => import("./text.js"),
  pdf: () => import("./pdf.js"),          // pdf.js, Apache-2.0
  photo: () => import("./photo.js"),      // Tesseract.js, Apache-2.0
};

export function kindOf(file) {
  if (file.type === "application/pdf" || /\.pdf$/i.test(file.name)) return "pdf";
  if (file.type.startsWith("image/")) return "photo";
  if (file.type === "text/plain" || /\.txt$/i.test(file.name)) return "text";
  return "";
}

export async function extractText(file, options = {}) {
  if (file.size > MAX_FILE_BYTES) throw new Error("too_big");
  const kind = kindOf(file);
  if (!kind) throw new Error("unsupported");
  const reader = await READERS[kind]();
  // NFKC: Chrome-made PDFs give Kangxi radicals ("⽣") for some ordinary characters; OCR may give full-width forms.
  return (await reader.read(file, options)).normalize("NFKC");
}
