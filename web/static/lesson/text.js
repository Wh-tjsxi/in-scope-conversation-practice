// text.js - the lesson reader for plain text files (see lesson.js for the shape every reader has).
export async function read(file) {
  return file.text();
}
