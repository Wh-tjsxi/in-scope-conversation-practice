// words/meanings.js - labels on the new words in the partner's line: a coloured underline with the word's meaning
// under it (from /talk "meanings": a dictionary look-up on the server, scene_practice/meanings.py). A word from the
// learner's lesson is labelled "★ goal" above. A meaning too long for its space is cut with "…"; a tap (or Enter)
// shows it whole. The meaning lives in a data attribute drawn by CSS, so the line's text stays exactly what the
// partner said, and nothing from the server is ever parsed as HTML.
//
//   SceneWords.label(markElement, meaning)     on a <mark class="new"> / <mark class="new target"> of index.html
//   SceneWords.button(addButton, meaning)       the "＋ word" button under the line: shows the meaning too
// Without this file the page marks new words as before.
(() => {
  const CSS = `
mark.new.glossed{display:inline-flex;flex-direction:column;align-items:center;vertical-align:top;line-height:1.25;
  border-bottom:0;padding:1px 3px 2px;cursor:pointer}
mark.new.glossed[data-meaning]::after{content:attr(data-meaning);display:block;align-self:stretch;margin:2px 0 0;
  padding-top:1px;border-top:2px dotted var(--accent,#c0521c);font-size:max(11px,.62em);font-weight:600;
  line-height:1.25;color:var(--new-ink,#9a3f12);vertical-align:baseline;text-align:center;white-space:nowrap;
  overflow:hidden;text-overflow:ellipsis;max-width:10em}
mark.new.glossed.open[data-meaning]::after{white-space:normal;max-width:16em}
mark.new.target.glossed[data-meaning]::after{border-top:2px solid var(--ok,#276a43);color:var(--ok,#276a43)}
mark.new.target.glossed::before{content:"★ goal";font-size:max(10px,.55em);font-weight:700;line-height:1;
  color:var(--ok,#276a43)}
:lang(zh-CN) mark.new.target.glossed::before{content:"★ 目标"}
mark.new.glossed:focus-visible{outline:2px solid var(--accent,#c0521c);outline-offset:1px}
.adds button[data-meaning]::after{content:attr(data-meaning);text-transform:none;letter-spacing:0;font-size:12px;
  opacity:1;font-weight:600}
.adds button.done[data-meaning]::after{content:attr(data-meaning)}`;

  function addStyle() {
    if (document.getElementById("scene-words-style")) return;
    const style = document.createElement("style");
    style.id = "scene-words-style";
    style.textContent = CSS;
    document.head.append(style);
  }

  function label(mark, meaning) {
    if (!mark || typeof meaning !== "string" || !meaning) return;
    addStyle();
    mark.classList.add("glossed");
    mark.dataset.meaning = meaning;
    mark.title = meaning;
    mark.tabIndex = 0;
    mark.setAttribute("role", "button");
    mark.setAttribute("aria-expanded", "false");
    mark.setAttribute("aria-label", `${mark.textContent}: ${meaning}`);
    const toggle = () => mark.setAttribute("aria-expanded", String(mark.classList.toggle("open")));
    mark.addEventListener("click", toggle);
    mark.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") { event.preventDefault(); toggle(); }
    });
  }

  function button(add, meaning) {
    if (!add || typeof meaning !== "string" || !meaning) return;
    addStyle();
    add.dataset.meaning = meaning;
    add.title = add.title ? `${meaning} · ${add.title}` : meaning;
  }

  window.SceneWords = { label, button };
})();
