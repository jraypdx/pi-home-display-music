"use strict";
/* Kitchen timers: the stopwatch button on the home screen.
   - No timers: tapping the button opens the wheel picker (hours + minutes) with START TIMER.
   - Timers exist: the button shows their countdowns; tapping opens the list (PAUSE/RESUME, RESET, +).
   - Any number of timers; the button shows the 2 that end soonest. When one finishes, a flashing "Time's up" popup loops the timer's sound (Timer1.mp3 or Timer2.mp3) until the screen is touched.
   Timers are kept in localStorage so a page reload doesn't lose them. Uses $, state and warmAudio/audioWarm from app.js. */

const TIMER_SHOWN = 2; // countdowns on the home-screen button
const timers = {
  list: [],      // { id, total, running, endAt (while running), remaining (while paused/reset) } — times in ms
  ringing: [],   // timers that finished and haven't been dismissed ({ total, sound })
  pickSound: 1,  // sound chosen in the "set" popup
  mode: null,    // popup: null (closed) | "set" | "list" | "done"
  nextId: 1,
  btnText: null,
};

const tRemaining = (t) => (t.running ? Math.max(0, t.endAt - Date.now()) : t.remaining);
function fmtCountdown(ms) {
  const s = Math.ceil(ms / 1000), h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), ss = s % 60;
  const p2 = (n) => String(n).padStart(2, "0");
  return h ? `${h}:${p2(m)}:${p2(ss)}` : `${m}:${p2(ss)}`;
}
function fmtLength(ms) {
  const mins = Math.round(ms / 60000), h = Math.floor(mins / 60), m = mins % 60;
  return [h ? `${h} hr` : "", m || !h ? `${m} min` : ""].filter(Boolean).join(" ");
}

/* ---------- storage ---------- */
function saveTimers() {
  try { localStorage.setItem("timers", JSON.stringify(timers.list)); } catch { /* storage unavailable */ }
}
function loadTimers() {
  try {
    const list = JSON.parse(localStorage.getItem("timers") || "[]");
    if (Array.isArray(list)) timers.list = list.filter((t) => t && t.total > 0);
  } catch { /* ignore */ }
  timers.nextId = Math.max(0, ...timers.list.map((t) => t.id || 0)) + 1;
}
function lastLength() {
  const v = Number(localStorage.getItem("timer-last"));
  return v > 0 ? v : 10 * 60000;
}

/* ---------- timer actions ---------- */
function addTimer(ms, sound) {
  timers.list.push({ id: timers.nextId++, total: ms, running: true, endAt: Date.now() + ms, remaining: ms, sound });
  try { localStorage.setItem("timer-last", String(ms)); } catch { /* ignore */ }
  saveTimers();
}
function toggleTimer(t) {
  if (t.running) { t.remaining = tRemaining(t); t.running = false; }
  else { t.endAt = Date.now() + t.remaining; t.running = true; }
  saveTimers();
}
function resetTimer(t) { t.running = false; t.remaining = t.total; saveTimers(); }
function removeTimer(t) { timers.list = timers.list.filter((x) => x !== t); saveTimers(); }

/* ---------- alarm sound: static/sounds/Timer1.mp3 (default) or Timer2.mp3, looped until dismissed ---------- */
const TIMER_SOUNDS = { 1: "/static/sounds/Timer1.mp3", 2: "/static/sounds/Timer2.mp3" };
const soundOf = (t) => (TIMER_SOUNDS[t?.sound] ? t.sound : 1);
const alarm = { audio: new Audio(), wakeLoop: null };
alarm.audio.preload = "auto";
alarm.audio.src = TIMER_SOUNDS[1];

function playSound(n, loop) {
  const a = alarm.audio, url = TIMER_SOUNDS[n] || TIMER_SOUNDS[1];
  if (!a.src.endsWith(url)) a.src = url;
  a.loop = loop;
  a.currentTime = 0;
  a.play().catch((e) => reportError("Timer sound: " + e.message));
}
function stopSound() { alarm.audio.pause(); alarm.audio.loop = false; }

function startAlarm(sound) {
  if (alarm.wakeLoop) return; // already ringing: keep the sound that's playing
  warmAudio();
  playSound(sound, true);
  // Light up (and keep lit) a screen that's off for the night
  wakeScreen("timer");
  alarm.wakeLoop = setInterval(() => wakeScreen("timer"), 30000);
}
function stopAlarm() {
  clearInterval(alarm.wakeLoop); alarm.wakeLoop = null;
  stopSound();
}

/* ---------- home-screen button ---------- */
// The timers that will end soonest: running ones by time left, then paused ones (which don't end on their own)
function soonestTimers() {
  return [...timers.list]
    .sort((a, b) => (b.running - a.running) || (tRemaining(a) - tRemaining(b)))
    .slice(0, TIMER_SHOWN);
}
function renderTimerButton() {
  const shown = soonestTimers();
  const text = shown.map((t) => fmtCountdown(tRemaining(t)) + (t.running ? "" : "p")).join("|");
  if (text === timers.btnText) return;
  timers.btnText = text;
  const btn = $("#tool-timer");
  btn.classList.toggle("has-timers", timers.list.length > 0);
  btn.classList.toggle("two", shown.length > 1);
  $("#tool-times").innerHTML = shown
    .map((t) => `<span class="${t.running ? "" : "paused"}">${fmtCountdown(tRemaining(t))}</span>`).join("");
}

/* ---------- popup ---------- */
const ICON_X = `<svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg>`;
const ICON_SOUND = `<svg viewBox="0 0 24 24"><path class="fill" d="M11 5L6 9H2v6h4l5 4z"/><path d="M15.5 8.5a5 5 0 0 1 0 7M19 5a10 10 0 0 1 0 14"/></svg>`;
const ICON_PLUS = `<svg viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></svg>`;

function openTimerPopup(mode) {
  timers.mode = mode;
  const ov = $("#timer-overlay"), sheet = $("#timer-sheet");
  ov.classList.toggle("ringing", mode === "done");
  if (mode === "set") {
    const ms = lastLength(), h = Math.floor(ms / 3600000), m = Math.round((ms % 3600000) / 60000);
    const items = (n) => Array.from({ length: n }, (_, i) => `<div class="tp-item">${String(i).padStart(2, "0")}</div>`).join("");
    sheet.innerHTML = `
      <div class="tp-wheels">
        <div class="tp-col"><div class="tp-wheel-wrap"><div class="tp-wheel" id="tp-h">${items(24)}</div></div><div class="tp-unit">hours</div></div>
        <div class="tp-col"><div class="tp-wheel-wrap"><div class="tp-wheel" id="tp-m">${items(60)}</div></div><div class="tp-unit">minutes</div></div>
      </div>
      <div class="tp-sounds">
        ${[1, 2].map((n) => `<button class="tp-sound${n === 1 ? " sel" : ""}" data-act="sound" data-sound="${n}">${ICON_SOUND}Sound ${n}</button>`).join("")}
      </div>
      <button class="tp-main" data-act="start" id="tp-start">START TIMER</button>`;
    timers.pickSound = 1;
    ov.hidden = false;
    setupWheel($("#tp-h"), h);
    setupWheel($("#tp-m"), m);
    updateStartBtn();
  } else if (mode === "list") {
    sheet.innerHTML = `
      <div class="tl-list">${timers.list.map((t) => {
        const label = t.running ? "PAUSE" : t.remaining < t.total ? "RESUME" : "START";
        return `<div class="tl-row${t.running ? "" : " paused"}" data-id="${t.id}">
          <div class="tl-info"><div class="tl-time">${fmtCountdown(tRemaining(t))}</div>
            <div class="tl-sub">${fmtLength(t.total)} timer${soundOf(t) !== 1 ? ` · Sound ${soundOf(t)}` : ""}${t.running ? "" : t.remaining < t.total ? " · paused" : ""}</div></div>
          <button class="tl-btn" data-act="toggle">${label}</button>
          <button class="tl-btn tl-reset" data-act="reset">RESET</button>
          <button class="tl-x" data-act="remove" aria-label="Delete timer">${ICON_X}</button>
        </div>`;
      }).join("")}</div>
      <button class="tp-add" data-act="add" aria-label="Add a timer">${ICON_PLUS}</button>`;
    ov.hidden = false;
  } else if (mode === "done") {
    const lengths = timers.ringing.map((r) => fmtLength(r.total));
    sheet.innerHTML = `
      <div class="td-title">TIME'S UP</div>
      <div class="td-sub">${lengths.join(" &amp; ")} timer${lengths.length > 1 ? "s" : ""}</div>
      <div class="td-hint">Touch anywhere to stop</div>`;
    ov.hidden = false;
  }
}
function closeTimerPopup() {
  if (timers.mode !== "done") stopSound(); // a sound preview from the picker
  timers.mode = null;
  $("#timer-overlay").hidden = true;
  $("#timer-overlay").classList.remove("ringing");
  $("#timer-sheet").innerHTML = "";
}

/* Scroll wheel: a snapping list of numbers; the one in the middle band is the value. */
function wheelValue(w) {
  const h = w.firstElementChild.offsetHeight;
  return Math.max(0, Math.min(w.children.length - 1, Math.round(w.scrollTop / h)));
}
function setupWheel(w, value) {
  const mark = () => {
    const v = wheelValue(w);
    [...w.children].forEach((el, i) => el.classList.toggle("sel", i === v));
    updateStartBtn();
  };
  w.scrollTop = value * w.firstElementChild.offsetHeight;
  w.addEventListener("scroll", () => requestAnimationFrame(mark), { passive: true });
  // Tapping a number scrolls it into the middle
  w.addEventListener("click", (e) => {
    const item = e.target.closest(".tp-item");
    if (item) w.scrollTo({ top: item.offsetTop - w.firstElementChild.offsetTop, behavior: "smooth" });
  });
  mark();
}
function pickedLength() {
  const h = $("#tp-h"), m = $("#tp-m");
  return h && m ? (wheelValue(h) * 60 + wheelValue(m)) * 60000 : 0;
}
function updateStartBtn() {
  const b = $("#tp-start");
  if (b) b.disabled = pickedLength() <= 0;
}

$("#tool-timer").addEventListener("click", () => {
  openTimerPopup(timers.list.length ? "list" : "set");
});

$("#timer-sheet").addEventListener("click", (e) => {
  const act = e.target.closest("[data-act]")?.dataset.act;
  if (!act || timers.mode === "done") return;
  const row = e.target.closest(".tl-row");
  const t = row && timers.list.find((x) => String(x.id) === row.dataset.id);
  if (act === "add") openTimerPopup("set");
  else if (act === "sound") {
    // Pick a sound and play it once as a preview
    timers.pickSound = Number(e.target.closest("[data-sound]").dataset.sound);
    document.querySelectorAll("#timer-sheet .tp-sound").forEach((b) => b.classList.toggle("sel", Number(b.dataset.sound) === timers.pickSound));
    warmAudio();
    playSound(timers.pickSound, false);
  }
  else if (act === "start") {
    const ms = pickedLength();
    if (ms <= 0) return;
    warmAudio(); // this touch unlocks audio for the alarm later
    addTimer(ms, timers.pickSound);
    closeTimerPopup();
  } else if (t) {
    if (act === "toggle") toggleTimer(t);
    else if (act === "reset") resetTimer(t);
    else if (act === "remove") removeTimer(t);
    if (timers.list.length) openTimerPopup("list"); else closeTimerPopup();
  }
  renderTimerButton();
});

// Tap outside the popup closes it. While ringing, any touch stops the sound and flashing at once,
// and the popup closes on the click that follows (so the touch can't also press something underneath).
const timerOverlay = $("#timer-overlay");
timerOverlay.addEventListener("pointerdown", () => {
  if (timers.mode === "done") { stopAlarm(); timerOverlay.classList.remove("ringing"); }
});
timerOverlay.addEventListener("click", (e) => {
  if (timers.mode === "done") {
    timers.ringing = [];
    closeTimerPopup();
    renderTimerButton();
  } else if (e.target === timerOverlay) closeTimerPopup();
});

/* ---------- tick ---------- */
function timerTick() {
  const now = Date.now();
  const done = timers.list.filter((t) => t.running && t.endAt <= now);
  if (done.length) {
    timers.list = timers.list.filter((t) => !done.includes(t));
    saveTimers();
    timers.ringing.push(...done.map((t) => ({ total: t.total, sound: soundOf(t) })));
    startAlarm(timers.ringing[0].sound);
    openTimerPopup("done");
  }
  renderTimerButton();
  if (timers.mode === "list") {
    document.querySelectorAll("#timer-sheet .tl-row").forEach((row) => {
      const t = timers.list.find((x) => String(x.id) === row.dataset.id);
      if (t) $(".tl-time", row).textContent = fmtCountdown(tRemaining(t));
    });
  }
  // Left open and untouched: close it like the other popups (never while ringing)
  if (timers.mode && timers.mode !== "done" && (now - state.lastTouch) / 1000 > state.settings.idle_return_seconds) closeTimerPopup();
}

loadTimers();
timerTick();
setInterval(timerTick, 250);
