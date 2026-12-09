/* On-screen keyboard (letters, numbers and symbols) for the SoundCloud / Spotify sign-in page.
   app/signin_tab.py adds this to the sign-in tab (and the frames inside it). A floating button opens the
   keyboard and the page is moved so the field being typed into stays visible; a Cancel button goes back
   to the dashboard. Keys are sent to the server through a DevTools binding (window.__hdKey) and typed into
   the page as real key presses, so any login form accepts them.
   (window.__hdKeyboardEmbedded = true switches to a mode where the host page opens/closes it itself
   through window.hdKeyboard and there's no floating button or Cancel.)
   Built with createElement + a constructed stylesheet (no innerHTML / <style>), so it also works on
   pages with strict Content-Security-Policy or Trusted Types. */
(function () {
  "use strict";
  if (window.__hdKeyboard) return;
  window.__hdKeyboard = true;
  const EMBED = !!window.__hdKeyboardEmbedded;
  if (window.top !== window) {
    // Inside a frame (e.g. SoundCloud's sign-in form): only report where the focused field is,
    // so the keyboard in the top page can keep it visible.
    document.addEventListener("focusin", (e) => {
      const r = e.target.getBoundingClientRect();
      try { parent.postMessage({ __hdFocus: { top: r.top, bottom: r.bottom } }, "*"); } catch (err) { /* ignore */ }
    }, true);
    return;
  }

  const PAGES = {
    abc: [
      ["1", "2", "3", "4", "5", "6", "7", "8", "9", "0"],
      ["q", "w", "e", "r", "t", "y", "u", "i", "o", "p"],
      ["{tab}", "a", "s", "d", "f", "g", "h", "j", "k", "l"],
      ["{shift}", "z", "x", "c", "v", "b", "n", "m", "{bksp}"],
      ["{sym}", "@", "{space}", ".", ".com", "{enter}", "{hide}"],
    ],
    sym: [
      ["1", "2", "3", "4", "5", "6", "7", "8", "9", "0"],
      ["!", "@", "#", "$", "%", "^", "&", "*", "(", ")"],
      ["-", "_", "=", "+", "[", "]", "{", "}", "\\", "|"],
      ["`", "~", ";", ":", "'", "\"", "<", ">", "/", "?", "{bksp}"],
      ["{abc}", ",", "{space}", ".", "{left}", "{right}", "{enter}", "{hide}"],
    ],
  };
  const LABEL = {
    "{tab}": "Tab", "{shift}": "⇧", "{bksp}": "⌫", "{sym}": "?123 #+=", "{abc}": "ABC",
    "{space}": "space", "{enter}": "Enter", "{hide}": "⌄", "{left}": "←", "{right}": "→",
  };
  const WIDE = { "{space}": 4, "{shift}": 1.5, "{bksp}": 1.5, "{sym}": 1.8, "{abc}": 1.5, "{enter}": 1.8, "{tab}": 1.3, ".com": 1.3 };
  const KEY = { "{bksp}": "Backspace", "{enter}": "Enter", "{tab}": "Tab", "{left}": "ArrowLeft", "{right}": "ArrowRight" };

  const CSS = `
    :host { all: initial; }
    * { box-sizing: border-box; font-family: system-ui, "Segoe UI", "Noto Sans", sans-serif; -webkit-tap-highlight-color: transparent; user-select: none; }
    .fab { position: fixed; right: 14px; bottom: 14px; width: 62px; height: 62px; border-radius: 50%; border: 0;
      background: #0894d4; color: #fff; box-shadow: 0 6px 20px rgba(0,0,0,.45); display: grid; place-items: center;
      z-index: 2147483647; opacity: .92; touch-action: none; }
    .fab:active { filter: brightness(1.15); }
    .cancel { position: fixed; right: 12px; top: 12px; height: 46px; padding: 0 18px; border-radius: 23px; border: 0;
      background: rgba(19,26,39,.9); color: #fff; font-size: 17px; font-weight: 600; box-shadow: 0 4px 16px rgba(0,0,0,.45);
      z-index: 2147483647; touch-action: none; }
    .cancel[hidden] { display: none; }
    .fab svg { width: 34px; height: 34px; fill: none; stroke: currentColor; stroke-width: 1.8; stroke-linecap: round; stroke-linejoin: round; }
    .kb { position: fixed; left: 0; right: 0; bottom: 0; z-index: 2147483647; background: #131a27; padding: 6px 6px 8px;
      box-shadow: 0 -6px 24px rgba(0,0,0,.5); display: flex; flex-direction: column; gap: 5px; touch-action: none; }
    .kb[hidden], .fab[hidden] { display: none; }
    .row { display: flex; gap: 5px; }
    .key { flex: 1 1 0; height: 40px; border: 0; border-radius: 7px; background: #263043; color: #e9edf4; font-size: 19px;
      display: grid; place-items: center; padding: 0; min-width: 0; }
    .key.fn { background: #1b2232; color: #b8c2d3; font-size: 15px; font-weight: 600; }
    .key.on { background: #0894d4; color: #fff; }
    .key.enter { background: #0894d4; color: #fff; }
    .key.down { filter: brightness(1.45); }
  `;

  const host = document.createElement("div");
  host.setAttribute("data-home-display-keyboard", "");
  const root = host.attachShadow({ mode: "closed" });
  try {
    const sheet = new CSSStyleSheet();
    sheet.replaceSync(CSS);
    root.adoptedStyleSheets = [sheet];
  } catch (e) { /* very old browser: unstyled but still usable */ }

  const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; };

  // Floating button with a keyboard icon
  const fab = el("button", "fab");
  fab.setAttribute("aria-label", "Show keyboard");
  const NS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  const shape = (name, attrs) => { const s = document.createElementNS(NS, name); for (const k in attrs) s.setAttribute(k, attrs[k]); svg.appendChild(s); };
  shape("rect", { x: "2", y: "6", width: "20", height: "12", rx: "2" });
  shape("path", { d: "M6 10h.01M10 10h.01M14 10h.01M18 10h.01M7 14h10" });
  fab.appendChild(svg);

  const kb = el("div", "kb");
  kb.hidden = true;
  fab.hidden = EMBED;
  // Sign-in tab only: go back to the dashboard without signing in.
  const cancel = el("button", "cancel", "✕ Cancel");
  cancel.hidden = EMBED;
  root.append(fab, kb, cancel);

  // For the dashboard (embedded mode): open / close it and hear when it does.
  const api = {
    onchange: null,
    get open() { return !kb.hidden; },
    get height() { return kb.hidden ? 0 : kb.getBoundingClientRect().height; },
    show() { kb.hidden = false; fab.hidden = true; changed(); },
    hide() { kb.hidden = true; fab.hidden = EMBED; changed(); },
  };
  window.hdKeyboard = api;
  function changed() {
    if (EMBED) { if (api.onchange) requestAnimationFrame(() => api.onchange(api.open)); }
    else requestAnimationFrame(makeRoom);
  }

  let page = "abc", shift = false, caps = false, lastShift = 0;

  function send(msg) {
    if (typeof window.__hdKey === "function") { window.__hdKey(JSON.stringify(msg)); return; }
    // In the dashboard itself (embedded mode, e.g. the Settings popup): type into this page directly.
    const a = document.activeElement;
    if (msg.text) document.execCommand("insertText", false, msg.text);
    else if (msg.key === "Backspace") document.execCommand("delete");
    else if (msg.key === "Enter") { if (a && a.blur) a.blur(); api.hide(); }
    else if ((msg.key === "ArrowLeft" || msg.key === "ArrowRight") && a && typeof a.selectionStart === "number") {
      const p = Math.max(0, Math.min(a.value.length, a.selectionStart + (msg.key === "ArrowLeft" ? -1 : 1)));
      a.setSelectionRange(p, p);
    }
  }

  function render() {
    kb.replaceChildren();
    for (const row of PAGES[page]) {
      const r = el("div", "row");
      for (const k of row) {
        const fn = k.startsWith("{") && k.length > 1;
        let label = fn ? LABEL[k] : k;
        if (!fn && page === "abc" && (shift || caps) && k.length === 1) label = k.toUpperCase();
        const b = el("button", "key" + (fn ? " fn" : "") + (k === "{enter}" ? " enter" : "") + (k === "{shift}" && (shift || caps) ? " on" : ""), label);
        b.dataset.k = k;
        b.style.flexGrow = WIDE[k] || 1;
        r.appendChild(b);
      }
      kb.appendChild(r);
    }
  }

  function press(k) {
    if (k === "{shift}") {
      const now = Date.now();
      if (caps) { caps = false; shift = false; }
      else if (shift && now - lastShift < 400) { caps = true; }   // double-tap: caps lock
      else shift = !shift;
      lastShift = now;
      render();
      return;
    }
    if (k === "{sym}") { page = "sym"; render(); return; }
    if (k === "{abc}") { page = "abc"; render(); return; }
    if (k === "{hide}") { api.hide(); return; }
    if (k === "{space}") { send({ text: " " }); return; }
    if (KEY[k]) { send({ key: KEY[k] }); return; }
    const text = page === "abc" && (shift || caps) && k.length === 1 ? k.toUpperCase() : k;
    send({ text });
    if (shift && !caps) { shift = false; render(); }
  }

  /* Keep the field being typed into visible above the keyboard (the screen is only 480px tall):
     add room at the bottom of the page and scroll the field up; if the page can't scroll, shift it up. */
  let shifted = 0, frameFocus = null; // frameFocus: focused field inside an iframe, reported by that frame
  const fieldRect = (a) => {
    const r = a.getBoundingClientRect();
    if (a.tagName === "IFRAME" && frameFocus && frameFocus.frame === a) return { top: r.top + frameFocus.top, bottom: r.top + frameFocus.bottom };
    return r;
  };
  window.addEventListener("message", (e) => {
    const f = e.data && e.data.__hdFocus;
    if (!f) return;
    const frame = [...document.querySelectorAll("iframe")].find((x) => x.contentWindow === e.source);
    if (!frame) return;
    frameFocus = { frame, top: f.top, bottom: f.bottom };
    if (!kb.hidden) setTimeout(makeRoom, 30);
  });
  function makeRoom() {
    if (EMBED) return; // the dashboard makes room itself
    const html = document.documentElement, body = document.body;
    if (shifted && body) { body.style.removeProperty("transform"); shifted = 0; }
    if (kb.hidden) { html.style.removeProperty("padding-bottom"); return; }
    const h = kb.getBoundingClientRect().height;
    html.style.setProperty("padding-bottom", h + "px", "important");
    const a = document.activeElement;
    if (!a || a === body || a === html) return;
    const limit = innerHeight - h - 16;
    let over = fieldRect(a).bottom - limit;
    if (over <= 0) return;
    for (let p = a.parentElement; p && over > 0; p = p.parentElement) { // scrollable containers first
      const oy = getComputedStyle(p).overflowY;
      if (p.scrollHeight > p.clientHeight && (oy === "auto" || oy === "scroll")) {
        p.scrollTop += over;
        over = fieldRect(a).bottom - limit;
      }
    }
    if (over > 0) { window.scrollBy(0, over); over = fieldRect(a).bottom - limit; }
    if (over > 0 && body) { // page doesn't scroll at all: slide it up
      shifted = Math.min(over, fieldRect(a).top - 8);
      if (shifted > 0) body.style.setProperty("transform", `translateY(${-shifted}px)`, "important");
    }
  }
  document.addEventListener("focusin", () => { if (!kb.hidden) setTimeout(makeRoom, 50); }, true);

  // Never take focus away from the field being typed into: act on pointerdown and cancel the default.
  root.addEventListener("pointerdown", (e) => {
    e.preventDefault();
    e.stopPropagation();
    if (e.target.closest(".fab")) { api.show(); return; }
    if (e.target.closest(".cancel")) { send({ cancel: true }); return; }
    const b = e.target.closest(".key");
    if (!b) return;
    b.classList.add("down");
    setTimeout(() => b.classList.remove("down"), 120);
    press(b.dataset.k);
  });
  for (const type of ["mousedown", "click", "touchstart", "contextmenu"]) {
    root.addEventListener(type, (e) => { e.preventDefault(); e.stopPropagation(); }, { passive: false });
  }

  render();
  function start() {
    if (!document.documentElement) return false;
    const attach = () => { if (!host.isConnected) document.documentElement.appendChild(host); };
    attach();
    // Single-page apps sometimes rebuild the document; put the keyboard back if it gets removed.
    new MutationObserver(attach).observe(document.documentElement, { childList: true });
    return true;
  }
  // Injected scripts can run before <html> exists; wait for it in that case.
  if (!start()) document.addEventListener("readystatechange", function once() {
    if (start()) document.removeEventListener("readystatechange", once);
  });
})();
