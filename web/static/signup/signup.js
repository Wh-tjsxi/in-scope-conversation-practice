// signup.js - asks a guest, once per browser, to sign up after their first practice conversation ends.
//
//   askOnce({dialog, reasons, links, onSignIn, storage = localStorage, delayMs = 1500}) -> boolean (shown or not)
//       dialog: the page's <dialog> with #signupWhy (list), #signupProviders, #signupGo and #signupLater inside.
//       reasons: the lines to show (the page builds them from the site's real allowance, /auth/me).
//       links: sign-in links (<a>) to show; none -> the "Log in" button, which calls onSignIn (the page's sign-in step).
// The page decides WHEN (a guest, the conversation ended); this module decides "only once" and does the showing.
const KEY = "signupAsked";

export function askOnce({dialog, reasons, links, onSignIn, storage = localStorage, delayMs = 1500}) {
  if (storage.getItem(KEY)) return false;
  storage.setItem(KEY, "1");
  const part = (selector) => dialog.querySelector(selector);
  part("#signupWhy").replaceChildren(...reasons.map((line) => Object.assign(document.createElement("li"), {textContent: line})));
  part("#signupProviders").replaceChildren(...links);
  part("#signupGo").hidden = links.length > 0;
  part("#signupGo").onclick = () => { dialog.close(); onSignIn(); };
  part("#signupLater").onclick = () => dialog.close();
  setTimeout(() => { if (!dialog.open) dialog.showModal(); }, delayMs);   // after the last line has been seen
  return true;
}
