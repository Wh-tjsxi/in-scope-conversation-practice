// try-words.js - the lesson words still to learn, as "try saying" chips by the learner's input. A tap puts the word
// into the line being typed; once the learner says it, the server moves it to their known words
// (scene_practice/dictionary.py learn) and the page shows it ticked.
//
//   render(box, {label, left, learned, input, title})
//       box: the element to fill; label: the text before the chips; left: the words still to learn; learned: words
//       learned in this scene (ticked, not tappable); input: the text box a tap writes into; title: the chips' tooltip.
//   insert(input, word): the word at the caret, spaced like the language (English words get spaces, Chinese none).
//
// No server calls and no page state: to replace it, give another module the same render().

export function render(box, {label = "", left = [], learned = [], input = null, title = ""}) {
  if (!left.length && !learned.length) { box.replaceChildren(); return; }
  const chips = left.map((word) => {
    const chip = document.createElement("button");
    chip.type = "button"; chip.className = "try"; chip.title = title;
    const text = document.createElement("span"); text.textContent = word;
    chip.append(text);
    chip.onclick = () => insert(input, word);
    return chip;
  });
  const done = learned.map((word) => {
    const tick = document.createElement("span"); tick.className = "done"; tick.textContent = "✓ " + word;
    return tick;
  });
  box.replaceChildren(label, ...chips, ...done);
}

export function insert(input, word) {
  if (!input || input.disabled) return;
  const start = input.selectionStart ?? input.value.length, end = input.selectionEnd ?? start;
  const before = input.value.slice(0, start), after = input.value.slice(end);
  const latin = /[A-Za-z]/.test(word);
  const pre = latin && before && !/\s$/.test(before) ? " " : "";
  const post = latin && after && !/^[\s.,!?]/.test(after) ? " " : "";
  const value = before + pre + word + post + after;
  if (input.maxLength > 0 && value.length > input.maxLength) return;
  input.value = value;
  const caret = (before + pre + word + post).length;
  input.focus();
  input.setSelectionRange(caret, caret);
  input.dispatchEvent(new Event("input", {bubbles: true}));
}
