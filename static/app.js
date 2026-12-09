"use strict";

const $ = (sel, el = document) => el.querySelector(sel);
const params = new URLSearchParams(location.search);

const POLL_MS = 60 * 1000; // ask the server every minute; it only hits the internet when its cache expires

const state = {
  settings: { clock_24h: false, idle_return_seconds: 120, event_colors: {} },
  weather: null, weatherErr: null,
  cal: null, calErr: null,
  view: "home",
  lastTouch: Date.now(),
  lastMinute: -1,
  lastDay: null,
  loadedAt: Date.now(),
};

/* ---------- send browser errors to the server log ---------- */
function reportError(msg) {
  try { navigator.sendBeacon("/api/log", JSON.stringify({ msg: String(msg).slice(0, 1000), view: document.getElementById("app")?.dataset.view })); } catch { /* ignore */ }
}
window.addEventListener("error", (e) => reportError(`${e.message} @ ${e.filename}:${e.lineno}`));
window.addEventListener("unhandledrejection", (e) => reportError("Unhandled: " + (e.reason?.stack || e.reason)));

/* ---------- setup: preview frame / kiosk ---------- */
(function setupFrame() {
  const m = /^(\d+)x(\d+)$/.exec(params.get("frame") || "");
  if (m) {
    document.documentElement.classList.add("framed");
    document.documentElement.style.setProperty("--frame-w", m[1] + "px");
    document.documentElement.style.setProperty("--frame-h", m[2] + "px");
  }
  if (params.has("kiosk")) document.documentElement.classList.add("kiosk");
})();

/* ---------- helpers ---------- */
const pad = (n) => String(n).padStart(2, "0");
const dayKey = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const parseKey = (k) => { const [y, m, d] = k.split("-").map(Number); return new Date(y, m - 1, d); };
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const is24 = () => !!state.settings.clock_24h;

function fmtTime(d, compact = false) {
  if (is24()) return `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  const h = d.getHours() % 12 || 12, m = d.getMinutes(), pm = d.getHours() >= 12;
  if (compact) return `${h}${m ? ":" + pad(m) : ""}${pm ? "p" : "a"}`;
  return `${h}:${pad(m)} ${pm ? "PM" : "AM"}`;
}
// Open-Meteo local time string "2026-11-10T14:00" -> "2 PM" / "14:00"
function fmtHourStr(t) {
  const h = Number(t.slice(11, 13));
  if (is24()) return `${pad(h)}:00`;
  return `${h % 12 || 12} ${h >= 12 ? "PM" : "AM"}`;
}
const weekday = (d, style = "short") => d.toLocaleDateString(undefined, { weekday: style });

async function getJSON(url) {
  const r = await fetch(url, { cache: "no-store" });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) { const e = new Error(j.error || `${r.status} ${r.statusText}`); e.status = r.status; throw e; }
  return j;
}

/* ---------- data ---------- */
async function loadSettings() {
  try { state.settings = { ...state.settings, ...(await getJSON("/api/settings")) }; } catch { /* keep defaults */ }
}
async function loadWeather() {
  try { state.weather = await getJSON("/api/weather"); state.weatherErr = state.weather.stale ? state.weather.error : null; }
  catch (e) { state.weatherErr = e.message; }
  renderWeather();
  renderWeek();
  renderStatus();
}
async function loadCalendar() {
  try {
    state.cal = await getJSON("/api/calendar"); state.calErr = null;
    if (state.cal.loading) setTimeout(loadCalendar, 5000); // server is still fetching from Google
  }
  catch (e) { state.calErr = e.message; }
  renderAgenda();
  renderWeek();
  renderStatus();
}

const eventsOn = (key) => (state.cal?.events || []).filter((e) => e.days.includes(key));

function eventTimeLabel(e, key, compact = false) {
  if (e.all_day) return "All day";
  const s = new Date(e.start), en = new Date(e.end);
  const startsHere = dayKey(s) === key;
  const endsHere = dayKey(new Date(en - 1)) === key;
  if (!startsHere && !endsHere) return "All day";
  if (!startsHere) return "until " + fmtTime(en, compact);
  return fmtTime(s, compact);
}

/* Shrink an element's font until `box` no longer overflows (fonts on the Pi are wider than on Windows). */
function fitFont(el, box, max, min = max * 0.6) {
  if (!el || !box) return;
  let size = max;
  el.style.fontSize = size + "px";
  while (box.scrollWidth > box.clientWidth + 1 && size > min) {
    size -= 2;
    el.style.fontSize = size + "px";
  }
}

/* ---------- rendering: clock ---------- */
function renderClock() {
  const now = new Date();
  const el = $("#clock-time");
  if (is24()) el.textContent = `${pad(now.getHours())}:${pad(now.getMinutes())}`;
  else el.innerHTML = `${now.getHours() % 12 || 12}:${pad(now.getMinutes())}<span class="ampm">${now.getHours() >= 12 ? "PM" : "AM"}</span>`;
  $("#clock-date").textContent = now.toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric" });
  fitNowTop();
}

/* Clock and current temperature share one row: shrink the temperature first, then the clock, until both fit. */
function fitNowTop() {
  const row = $("#now-top"), clock = $("#clock-time"), temp = $(".cur-temp");
  let c = 100, t = 72;
  const apply = () => { clock.style.fontSize = c + "px"; if (temp) temp.style.fontSize = t + "px"; };
  apply();
  while (row.scrollWidth > row.clientWidth + 1 && (c > 64 || t > 56)) {
    if (t > 56) t -= 2; else c -= 2;
    apply();
  }
}

/* ---------- rendering: weather ---------- */
function renderWeather() {
  const cur = $("#current"), info = $("#cur-info"), strip = $("#hourly");
  const w = state.weather;
  if (!w) {
    cur.innerHTML = state.weatherErr
      ? `<div class="msg">Weather unavailable<br><small>${esc(state.weatherErr)}</small></div>`
      : `<div class="msg">Loading weather…</div>`;
    info.innerHTML = "";
    $("#cur-label").textContent = "";
    strip.innerHTML = "";
    return;
  }
  const c = w.current, t = w.today || {};
  // Top left: icon + temperature; the condition goes on the next line, level with the date
  cur.innerHTML = `
    <div class="cur-main">
      ${weatherIcon(c.icon, c.is_day)}
      <div class="cur-temp">${c.temp}<sup>${esc(w.units.temp)}</sup></div>
    </div>`;
  $("#cur-label").textContent = c.label;
  // Along the bottom: the rest of the details
  const stat = (k, v) => `<div class="stat"><span class="stat-k">${k}</span><span class="stat-v">${v}</span></div>`;
  info.innerHTML =
    stat("High / Low", `${t.high ?? "–"}° / ${t.low ?? "–"}°`) +
    stat("Feels like", `${c.feels_like}°`) +
    stat("Humidity", `${c.humidity}%`) +
    stat("Wind", `${c.wind} <small>${esc(w.units.wind)}</small>`) +
    stat("Rain", `${t.precip ?? 0}%`);
  fitNowTop();

  const today = (w.hourly[0]?.time || "").slice(0, 10);
  strip.innerHTML = w.hourly.map((h, i) => {
    const newDay = i > 0 && h.time.slice(0, 10) !== w.hourly[i - 1].time.slice(0, 10);
    const label = i === 0 ? "Now"
      : newDay && h.time.slice(0, 10) !== today ? weekday(parseKey(h.time.slice(0, 10)))
      : fmtHourStr(h.time);
    return `<div class="hour${i === 0 ? " first" : ""}${newDay ? " new-day" : ""}">
      <div class="h-time">${label}</div>
      ${weatherIcon(h.icon, h.is_day)}
      <div class="h-temp">${i === 0 ? c.temp : h.temp}°</div>
      <div class="h-pop">${h.precip >= 10 ? h.precip + "%" : ""}</div>
    </div>`;
  }).join("");
}

/* ---------- rendering: today's agenda + coming up ---------- */
function renderAgenda() {
  const el = $("#agenda"), upEl = $("#upcoming");
  const cal = state.cal;
  if (!cal || cal.loading) {
    upEl.innerHTML = "";
    el.innerHTML = state.calErr
      ? `<div class="msg">Calendar unavailable<br><small>${esc(state.calErr)}</small></div>`
      : `<div class="msg">Loading calendar…</div>`;
    return;
  }
  const now = new Date(), key = dayKey(now);
  const todays = eventsOn(key);

  const rows = todays.map((e) => {
    const s = new Date(e.start), en = new Date(e.end);
    const past = !e.all_day && en <= now;
    const live = !e.all_day && s <= now && now < en;
    return `<div class="ev ${e.kind}${past ? " past" : ""}" style="--c:${esc(e.color)}">
      <div class="ev-time">${eventTimeLabel(e, key)}</div>
      <div class="ev-bar"></div>
      <div class="ev-body">
        <div class="ev-title">${esc(e.title)}${live ? `<span class="now-tag">NOW</span>` : ""}</div>
        ${e.location ? `<div class="ev-loc">${esc(e.location)}</div>` : ""}
      </div>
    </div>`;
  }).join("");

  // "Coming up": events marked with "@" in the title, after today, within the week
  const seen = new Set(todays.map((e) => e.id));
  const flagged = (cal.events || []).filter((e) => !seen.has(e.id) && e.flagged && e.days[0] > key);
  // Same title at several times -> keep only the last one (events are already in time order).
  const lastByTitle = new Map(flagged.map((e) => [e.title.trim().toLowerCase(), e]));
  const keep = new Set(lastByTitle.values());
  const upcoming = flagged.filter((e) => keep.has(e));
  const upRows = upcoming.map((e) => {
    const d = parseKey(e.days[0]);
    return `<div class="up ${e.kind}" style="--c:${esc(e.color)}">
      <span class="up-dot"></span>
      <span class="up-day">${weekday(d)}</span>
      <span class="up-time">${e.all_day ? "All day" : fmtTime(new Date(e.start), true)}</span>
      <span class="up-title">${esc(e.title)}</span>
    </div>`;
  }).join("");

  const remaining = todays.filter((e) => e.all_day || new Date(e.end) > now).length;
  el.innerHTML = `
    <div class="agenda-scroll">
      <div class="sec-head"><span>Today ${cal.demo ? `<span class="badge">sample data</span>` : ""}</span>
        <span class="count">${todays.length ? `${remaining} of ${todays.length} left` : ""}</span></div>
      ${rows || `<div class="empty">Nothing scheduled today</div>`}
    </div>
    ${cal.errors?.length ? `<div class="warn">⚠ ${esc(cal.errors.join(" · "))}</div>` : ""}`;
  upEl.innerHTML = `
    <div class="agenda-scroll">
      <div class="sec-head"><span>Coming up this week</span></div>
      ${upRows || `<div class="empty">No @ events this week</div>`}
    </div>`;
}

/* ---------- rendering: week ---------- */
function weekKeys() {
  const start = new Date(); start.setHours(0, 0, 0, 0);
  return Array.from({ length: 7 }, (_, i) => dayKey(new Date(start.getFullYear(), start.getMonth(), start.getDate() + i)));
}
function dailyFor(key) { return (state.weather?.daily || []).find((d) => d.date === key); }

function renderWeek() {
  const el = $("#week");
  const now = new Date();
  el.innerHTML = weekKeys().map((key, i) => {
    const d = parseKey(key), w = dailyFor(key);
    const evs = eventsOn(key).map((e) => {
      const past = !e.all_day && new Date(e.end) <= now;
      return e.all_day
        ? `<div class="chip all_day" style="--c:${esc(e.color)}">${esc(e.title)}</div>`
        : `<div class="chip appointment${past ? " past" : ""}" style="--c:${esc(e.color)}"><span class="t">${eventTimeLabel(e, key, true)}</span>${esc(e.title)}</div>`;
    }).join("");
    return `<div class="day${i === 0 ? " is-today" : ""}" data-key="${key}">
      <div class="d-head"><span class="d-name">${i === 0 ? "Today" : weekday(d)}</span><span class="d-date">${d.getDate()}</span></div>
      <div class="d-wx">${w ? `${weatherIcon(w.icon, true)}
        <div><div class="d-temps">${w.high}°<span>${w.low}°</span></div>
        <div class="d-pop">${w.precip >= 10 ? w.precip + "%" : ""}</div></div>` : ""}</div>
      <div class="d-events">${evs || (state.cal && !state.cal.loading ? `<div class="no-ev">—</div>` : "")}</div>
    </div>`;
  }).join("");
  if (state.view === "week") fitWeekChips();
}

// Hide chips that don't fit in a day column and show "+N more" instead.
function fitWeekChips() {
  document.querySelectorAll("#week .d-events").forEach((box) => {
    const chips = [...box.querySelectorAll(".chip")];
    if (box.scrollHeight <= box.clientHeight + 1) return;
    const more = document.createElement("div");
    more.className = "more";
    box.appendChild(more);
    let hidden = 0;
    while (box.scrollHeight > box.clientHeight + 1 && hidden < chips.length) {
      chips[chips.length - 1 - hidden].style.display = "none";
      hidden++;
      more.textContent = `+${hidden} more`;
    }
  });
}

/* ---------- day detail overlay ---------- */
function openDay(key) {
  const d = parseKey(key), w = dailyFor(key), evs = eventsOn(key);
  const now = new Date();
  $("#sheet").innerHTML = `
    <div class="sheet-head">
      ${w ? weatherIcon(w.icon, true) : ""}
      <div>
        <div class="sheet-title">${d.toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric" })}</div>
        <div class="sheet-sub">${w ? `${esc(w.label)} · H ${w.high}° L ${w.low}°${w.precip ? ` · Rain ${w.precip}%` : ""}` : ""}</div>
      </div>
      <button class="sheet-close">Close</button>
    </div>
    <div class="sheet-body">
      ${evs.map((e) => {
        const past = !e.all_day && new Date(e.end) <= now;
        const endsHere = !e.all_day && e.end > e.start && dayKey(new Date(new Date(e.end) - 1)) === key && dayKey(new Date(e.start)) === key;
        return `<div class="ev ${e.kind}${past ? " past" : ""}" style="--c:${esc(e.color)}">
          <div class="ev-time">${eventTimeLabel(e, key)}${endsHere ? `<br><small>to ${fmtTime(new Date(e.end))}</small>` : ""}</div>
          <div class="ev-bar"></div>
          <div class="ev-body"><div class="ev-title">${esc(e.title)}</div>
            <div class="ev-loc">${esc([e.location, e.calendar].filter(Boolean).join(" · "))}</div></div>
        </div>`;
      }).join("") || `<div class="empty">Nothing scheduled</div>`}
    </div>`;
  $("#overlay").hidden = false;
}
const closeOverlay = () => { $("#overlay").hidden = true; };

/* ---------- nav, status, legend ---------- */
function setView(v) {
  const t0 = performance.now();
  requestAnimationFrame(() => setTimeout(() => {
    const ms = performance.now() - t0;
    if (ms > 500) reportError(`Slow: switching to ${v} took ${(ms / 1000).toFixed(1)}s to draw`);
  }));
  state.view = v;
  document.querySelectorAll(".view").forEach((el) => el.classList.toggle("active", el.id === "view-" + v));
  document.querySelectorAll(".vt-opt").forEach((el) => el.classList.toggle("active", el.dataset.view === v));
  $("#app").dataset.view = v;
  if (v !== "music") showQueue(false);
  if (v === "week") renderWeek();
  if (v === "home") { renderClock(); renderWeather(); }
  if (v === "music") openMusic();
}

function renderLegend() {
  const c = state.settings.event_colors || {};
  $("#legend").innerHTML =
    `<span><i style="--c:${esc(c.appointment || "#0894D4")}"></i>Appointment</span>` +
    `<span><i style="--c:${esc(c.all_day || "#F5A524")}"></i>All-day event</span>`;
}

function renderStatus() {
  const w = state.weather;
  const bad = state.weatherErr || state.calErr || state.cal?.errors?.length;
  const parts = [];
  // The location is hidden on the home screen, where the nav panel is narrow.
  if (w) parts.push(`<span class="st-loc">${esc(w.location)}${w.fetched_at ? " · " : ""}</span>`);
  if (w?.fetched_at) parts.push("Updated " + fmtTime(new Date(w.fetched_at)));
  const title = [state.weatherErr, state.calErr].filter(Boolean).join(" | ");
  // No status dot: the text turns red instead when weather or calendar can't be fetched.
  $("#status").innerHTML = `<span title="${esc(title)}">${parts.join("")}</span>`;
  $("#status").classList.toggle("bad", !!bad);
}

/* ---------- input ---------- */
document.querySelectorAll(".nav-btn").forEach((b) => b.addEventListener("click", () => setView(b.dataset.view)));
$("#view-toggle").addEventListener("click", () => setView(state.view === "week" ? "home" : "week"));
$("#week").addEventListener("click", (ev) => {
  const day = ev.target.closest(".day");
  if (day) openDay(day.dataset.key);
});
$("#overlay").addEventListener("click", (ev) => {
  if (ev.target.id === "overlay" || ev.target.closest(".sheet-close")) closeOverlay();
});
/* ---------- night-time screen off: a touch wakes it ----------
   The server turns the screen off at night and watches the touchscreen itself to wake it. Here, the tap
   that wakes a dark screen is swallowed (so it can't press a button nobody can see), and the server is
   told about touches, which also wakes it if the server can't read the touchscreen directly. */
const dispScreen = { dark: false, woken: false, lastPing: 0, swallowUntil: 0 };
function wakeScreen(reason) {
  dispScreen.lastPing = Date.now();
  dispScreen.dark = false; // lit (or about to be): don't swallow the next touch
  fetch("/api/display/wake", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ reason }) }).catch(() => {});
}
async function pollScreen() {
  try {
    const st = await (await fetch("/api/display")).json();
    dispScreen.dark = !st.on;
    dispScreen.woken = !!st.woken;
  } catch { /* server restarting */ }
}
window.addEventListener("pointerdown", (e) => {
  if (dispScreen.dark) {
    dispScreen.dark = false;
    dispScreen.swallowUntil = Date.now() + 1500;
    e.preventDefault();
    e.stopImmediatePropagation();
    wakeScreen("touch");
  } else if (dispScreen.woken && Date.now() - dispScreen.lastPing > 30000) {
    wakeScreen("touch"); // still in use: keep it lit
  }
}, { capture: true });
for (const type of ["click", "touchstart"]) {
  window.addEventListener(type, (e) => {
    if (Date.now() < dispScreen.swallowUntil) { e.preventDefault(); e.stopImmediatePropagation(); if (type === "click") dispScreen.swallowUntil = 0; }
  }, { capture: true, passive: false });
}
setInterval(pollScreen, 3000);
pollScreen();

document.addEventListener("pointerdown", () => { state.lastTouch = Date.now(); }, { capture: true });
document.addEventListener("contextmenu", (e) => e.preventDefault()); // long-press on touchscreens

// Swipe left/right to switch views (ignored on the scrollable hourly strip).
let swipe = null;
document.addEventListener("touchstart", (e) => {
  swipe = e.target.closest(".hourly, .overlay, .np-progress, .mc-vol, .queue-pop") ? null : { x: e.touches[0].clientX, y: e.touches[0].clientY };
}, { passive: true });
document.addEventListener("touchend", (e) => {
  if (!swipe) return;
  const dx = e.changedTouches[0].clientX - swipe.x, dy = e.changedTouches[0].clientY - swipe.y;
  if (Math.abs(dx) > 70 && Math.abs(dx) > Math.abs(dy) * 1.5) setView(dx < 0 ? "week" : "home");
  swipe = null;
}, { passive: true });

/* ---------- music player ---------- */
// Three sources share one queue and one set of controls:
//   files / SoundCloud -> the <audio> element below;  Spotify -> the background Spotify player on the server.
const audio = $("#audio");
const SOURCES = {
  files: { api: "/api/music", name: "Music" },
  soundcloud: { api: "/api/soundcloud", name: "SoundCloud" },
  spotify: { api: "/api/spotify", name: "Spotify" },
};
const music = {
  src: "files", // tab being browsed
  tabs: { files: { dir: "", listing: null, scroll: {} }, soundcloud: { dir: "", listing: null, scroll: {} }, spotify: { dir: "", listing: null, scroll: {} } },
  original: [], queue: [], index: -1,
  upNext: [],    // songs added to the queue by holding them: played next, before the rest of the list
  shuffle: false, repeat: "off", // off | all | one
  converting: false, errors: 0, seeking: false,
  pausedAt: 0,   // when music was paused (home-screen play button lingers for PP_LINGER_MS)
  startT: null,  // load timing for the current track, to report slow starts
  volume: 80,
  signinTimer: null,
};
const PP_LINGER_MS = 5 * 60 * 1000;
const tab = () => music.tabs[music.src];

/* Keep the browser's audio output open all the time, so pressing play doesn't wait for it to wake up
   (Chromium's audio process and the Pi's sound server both shut down when nothing is playing).
   A silent Web Audio source does this at very little CPU cost. */
const audioWarm = { ctx: null, get state() { return this.ctx ? this.ctx.state : this.err || "not started"; } };
function warmAudio() {
  try {
    if (!audioWarm.ctx) {
      const Ctx = window.AudioContext || window.webkitAudioContext;
      if (!Ctx) { audioWarm.err = "unsupported"; return; }
      audioWarm.ctx = new Ctx({ latencyHint: "playback" });
      const silence = audioWarm.ctx.createConstantSource();
      silence.offset.value = 0;
      silence.connect(audioWarm.ctx.destination);
      silence.start();
    }
    // Browsers only allow audio to start after a touch unless the kiosk flag allows autoplay.
    if (audioWarm.ctx.state !== "running") audioWarm.ctx.resume().catch(() => {});
  } catch (e) { audioWarm.err = "failed: " + e.message; }
}
document.addEventListener("pointerdown", warmAudio, { capture: true });
const ICON_FOLDER = `<svg viewBox="0 0 24 24"><path d="M3 6a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>`;
const ICON_LIST = `<svg viewBox="0 0 24 24"><path d="M4 6h12M4 11h12M4 16h7"/><path class="fill" d="M16 14l5 3-5 3z"/></svg>`;
const ICON_HEART = `<svg viewBox="0 0 24 24"><path d="M12 20s-7-4.4-7-10a4 4 0 0 1 7-2.6A4 4 0 0 1 19 10c0 5.6-7 10-7 10z"/></svg>`;
const ICON_NOTE = `<svg viewBox="0 0 24 24"><path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/></svg>`;
const ICON_PLAYING = `<svg viewBox="0 0 24 24"><path class="fill" d="M11 5L6 9H2v6h4l5 4z"/><path d="M15.5 8.5a5 5 0 0 1 0 7M19 5a10 10 0 0 1 0 14"/></svg>`;
const enc = encodeURIComponent;
const curTrack = () => music.queue[music.index] || null;
const sourceOf = (t) => t?.source || "files";
const isSpot = (t = curTrack()) => sourceOf(t) === "spotify";

function fmtDur(sec) {
  if (!isFinite(sec) || sec < 0) return "0:00";
  sec = Math.floor(sec);
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
  return h ? `${h}:${pad(m)}:${pad(s)}` : `${m}:${pad(s)}`;
}
function shuffled(arr) {
  const a = arr.slice();
  for (let i = a.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [a[i], a[j]] = [a[j], a[i]]; }
  return a;
}
async function postJSON(url, body) {
  const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) { const e = new Error(j.error || `${r.status} ${r.statusText}`); e.status = r.status; throw e; }
  return j;
}
// Small cached cover for the music lists (local songs by path; Spotify/SoundCloud songs and playlists by picture address)
const thumbUrl = (item, file = false) => (file ? "/api/thumb?file=" + enc(item.path) : item.art ? "/api/thumb?u=" + enc(item.art) : "");
const artUrl = (t) => (sourceOf(t) === "files" ? "/api/music/art?path=" + enc(t.path) : t.art || "");

/* ----- SoundCloud playback: HLS through hls.js into the same <audio> element ----- */
let hls = null;
// hls.js (300 KB) is only loaded the first time a SoundCloud track plays.
let hlsLoader = null;
function loadHlsJs() {
  hlsLoader ??= new Promise((resolve) => {
    const s = document.createElement("script");
    s.src = "/static/vendor/hls.light.min.js";
    s.onload = s.onerror = () => resolve();
    document.head.appendChild(s);
  });
  return hlsLoader;
}
function detachHls() {
  if (hls) { hls.destroy(); hls = null; }
}
async function startSoundCloud(t, autoplay) {
  let j;
  try {
    [j] = await Promise.all([getJSON("/api/soundcloud/stream?id=" + t.id), loadHlsJs()]);
  } catch (e) {
    if (curTrack() === t) skipTrack(t, e.message);
    return;
  }
  if (curTrack() !== t) return;
  if (j.kind === "hls" && window.Hls && Hls.isSupported()) {
    hls = new Hls({ maxBufferLength: 30, maxMaxBufferLength: 60 });
    hls.on(Hls.Events.ERROR, (_, d) => { if (d.fatal && curTrack() === t) { detachHls(); skipTrack(t, "Can't play this track"); } });
    hls.loadSource(j.url);
    hls.attachMedia(audio);
  } else {
    audio.src = j.url;
  }
  if (autoplay) audio.play().catch(() => {});
}
function skipTrack(t, why) {
  $("#np-artist").textContent = why + " — skipping";
  if (++music.errors < Math.min(5, music.queue.length)) setTimeout(() => { if (curTrack() === t) nextTrack(true); }, 1500);
}

/* ----- Spotify playback: Spotify's Web Playback SDK runs in this page, which makes the display a
   Spotify Connect device ("Home Display"). Needs Premium, and Widevine in Chromium. ----- */
const sdk = { player: null, deviceId: null, error: null, playError: null, last: null, ended: 0, loading: null };

function sdkRemember(state) {
  if (!state) return;
  const now = Date.now();
  // A song that finished: it was playing near its end, and is now paused back at 0.
  if (sdk.last && !sdk.last.state.paused) {
    const predicted = sdk.last.state.position + (now - sdk.last.t);
    if (state.paused && state.position === 0 && predicted >= sdk.last.state.duration - 5000) sdk.ended++;
  }
  sdk.last = { state, t: now };
  if (!state.paused) sdk.playError = null;
}

async function widevineAdvice() {
  let advice = null;
  try { advice = (await getJSON("/api/spotify/status")).widevine_problem; } catch { /* use the generic text */ }
  return advice || "Chromium can't play Spotify's protected audio (Widevine is missing): sudo apt install libwidevinecdm0, then restart the Pi";
}

function sdkLoad() {
  if (sdk.loading) return sdk.loading;
  sdk.loading = (async () => {
    // Spotify's songs are DRM protected: without Widevine the player registers but never plays.
    const ok = navigator.requestMediaKeySystemAccess && await navigator.requestMediaKeySystemAccess("com.widevine.alpha", [
      { initDataTypes: ["cenc"], audioCapabilities: [{ contentType: 'audio/mp4; codecs="mp4a.40.2"' }] },
      { audioCapabilities: [{ contentType: 'audio/webm; codecs="opus"' }] },
    ]).then(() => true, () => false);
    if (!ok) { sdk.error = await widevineAdvice(); return; }
    await new Promise((resolve, reject) => {
      window.onSpotifyWebPlaybackSDKReady = resolve;
      const tag = document.createElement("script");
      tag.src = "https://sdk.scdn.co/spotify-player.js";
      tag.onerror = () => reject(new Error("Couldn't load Spotify's player (no internet?)"));
      document.head.appendChild(tag);
    }).catch((e) => { sdk.error = e.message; });
    if (sdk.error) return;
    const p = new Spotify.Player({
      name: "Home Display",
      volume: music.volume / 100,
      getOAuthToken: (cb) => getJSON("/api/spotify/token").then((j) => cb(j.access_token))
        .catch((e) => { sdk.error = "Spotify sign-in problem: " + e.message; }),
    });
    p.addListener("ready", ({ device_id }) => { sdk.deviceId = device_id; sdk.error = null; });
    p.addListener("not_ready", () => { sdk.deviceId = null; });
    p.addListener("initialization_error", async ({ message }) => { sdk.error = `Spotify player can't start: ${message}. ${await widevineAdvice()}`; });
    p.addListener("authentication_error", ({ message }) => { sdk.error = "Spotify sign-in problem: " + message; });
    p.addListener("account_error", () => { sdk.error = "Playing Spotify music needs Spotify Premium"; });
    p.addListener("playback_error", ({ message }) => { sdk.playError = "Spotify couldn't play: " + message; });
    p.addListener("player_state_changed", sdkRemember);
    sdk.player = p;
    p.connect();
    // State events only arrive on changes; refresh the position regularly too.
    setInterval(() => { p.getCurrentState().then((st) => { if (st) sdkRemember(st); }).catch(() => {}); }, 2000);
  })();
  return sdk.loading;
}

// The player's device id, once Spotify has registered it.
async function sdkDevice(timeout = 30000) {
  await sdkLoad();
  const until = performance.now() + timeout;
  while (!sdk.deviceId && !sdk.error && performance.now() < until) await sleep(250);
  if (sdk.deviceId) return sdk.deviceId;
  throw new Error(sdk.error || "The Spotify player didn't start in time");
}

function sdkInfo() {
  const s = sdk.last && sdk.last.state;
  const cur = s && s.track_window && s.track_window.current_track;
  return {
    ready: !!sdk.deviceId, error: sdk.error, play_error: sdk.playError,
    paused: s ? s.paused : true,
    position: s ? (s.paused ? s.position : Math.min(s.duration, s.position + (Date.now() - sdk.last.t))) : 0,
    duration: s ? s.duration : 0,
    uri: cur ? cur.uri : null,
    linked_uri: cur && cur.linked_from ? cur.linked_from.uri : null,
    ended: sdk.ended,
  };
}

const spot = { paused: true, pos: 0, dur: 0, at: 0, busy: false, done: false, ended: null, confirmAt: 0, timer: null };
const spotTime = () => (spot.paused ? spot.pos : spot.pos + (performance.now() - spot.at) / 1000);
function setSpotPaused(paused, pos) {
  const was = spot.paused;
  spot.pos = pos; spot.at = performance.now(); spot.paused = paused;
  if (was !== paused) (paused ? onPause : onPlay)();
}
function spotControl(action, body = {}, pausedAfter) {
  if (pausedAfter !== undefined) setSpotPaused(pausedAfter, spotTime());
  const p = sdk.player;
  if (!p) return;
  const run = { pause: () => p.pause(), resume: () => p.resume(), seek: () => p.seek(body.ms || 0),
                volume: () => p.setVolume(Math.max(0, Math.min(1, body.volume ?? 0.8))) }[action];
  if (run) Promise.resolve(run()).catch((e) => reportError(`Spotify ${action}: ${e.message}`));
}
async function startSpotify(t) {
  spot.busy = true; spot.done = false; spot.dur = t.duration || 0;
  setSpotPaused(false, 0);
  try {
    const device = await sdkDevice();
    if (curTrack() !== t) return;
    sdk.playError = null;
    sdk.player.setVolume(music.volume / 100).catch(() => {});
    try {
      await postJSON("/api/spotify/play", { uri: t.uri, device_id: device });
    } catch (e) {
      if (e.status !== 400 || !/\(404\)/.test(e.message)) throw e;
      // Spotify forgot this device (e.g. after a long idle): reconnect and try once more.
      sdk.deviceId = null;
      sdk.player.disconnect();
      await sdk.player.connect();
      await postJSON("/api/spotify/play", { uri: t.uri, device_id: await sdkDevice() });
    }
  } catch (e) {
    if (curTrack() !== t) return;
    spot.busy = false; spot.done = true;
    setSpotPaused(true, 0);
    $("#np-artist").textContent = e.message;
    return;
  }
  if (curTrack() !== t) return;
  music.errors = 0;
  spot.busy = false; spot.ended = null; spot.confirmAt = performance.now();
  spot.pos = 0; spot.at = performance.now();
  if (!spot.timer) spot.timer = setInterval(pollSpot, 1000);
}
function pollSpot() {
  if (!isSpot()) { clearInterval(spot.timer); spot.timer = null; return; }
  if (spot.busy || spot.done) return;
  const s = sdkInfo();
  if (!s.ready) {
    if (!spot.paused) setSpotPaused(true, spotTime());
    if (s.error) $("#np-artist").textContent = s.error;
    return;
  }
  if (s.play_error && s.paused) { // e.g. a DRM / audio problem
    if (!spot.paused) setSpotPaused(true, spotTime());
    $("#np-artist").textContent = s.play_error;
    return;
  }
  const t = curTrack();
  if (spot.ended == null) spot.ended = s.ended; // count of finished songs when ours started
  if (s.ended > spot.ended) { spot.ended = s.ended; onEnded(); return; }
  const ours = s.uri === t.uri || s.linked_uri === t.uri;
  if (s.uri && !ours) {
    // Spotify moved on by itself (autoplay after our song): treat it as the end of the song.
    if (performance.now() - spot.confirmAt > 4000) onEnded();
    return;
  }
  if (!ours) return;
  if (s.duration) spot.dur = s.duration / 1000;
  if (!music.seeking) { spot.pos = s.position / 1000; spot.at = performance.now(); }
  if (s.paused !== spot.paused) setSpotPaused(s.paused, s.position / 1000);
  renderProgress();
}

/* ----- one interface over both engines ----- */
const player = {
  get paused() { return isSpot() ? spot.paused : audio.paused; },
  get time() { return isSpot() ? Math.min(spotTime(), spot.dur || Infinity) : audio.currentTime; },
  get duration() { return isSpot() ? spot.dur || curTrack()?.duration || NaN : audio.duration; },
  play() { if (isSpot()) spotControl("resume", {}, false); else audio.play().catch(() => {}); },
  pause() { if (isSpot()) spotControl("pause", {}, true); else audio.pause(); },
  seek(sec) {
    if (isSpot()) { spot.pos = sec; spot.at = performance.now(); spotControl("seek", { ms: Math.round(sec * 1000) }); }
    else audio.currentTime = sec;
  },
};
function onPlay() { music.pausedAt = 0; renderNowPlaying(); }
function onPause() { music.pausedAt = Date.now(); renderNowPlaying(); }
function onEnded() {
  if (music.repeat === "one") { if (isSpot()) loadTrack(true); else { audio.currentTime = 0; audio.play().catch(() => {}); } }
  else nextTrack(true);
}

/* ----- browsing: tabs, sign-in screens, folders ----- */
async function openMusic() {
  await showSource(music.src);
}

async function showSource(src) {
  music.src = src;
  music.signingIn = false;
  clearTimeout(music.signinTimer);
  document.querySelectorAll(".lib-tab").forEach((b) => b.classList.toggle("active", b.dataset.src === src));
  // Show what this tab had last time straight away (from memory), then check in with the server.
  if (tab().listing) renderLibrary();
  else { setHead({ title: SOURCES[src].name }); $("#lib-list").innerHTML = `<div class="msg">Loading…</div>`; }
  if (src === "files") return browseMusic(tab().dir, true);
  let st;
  const t0 = performance.now();
  try { st = await getJSON(SOURCES[src].api + "/status"); } catch (e) { st = { error: e.message }; }
  if (performance.now() - t0 > 800) reportError(`Slow: ${src} status took ${((performance.now() - t0) / 1000).toFixed(1)}s`);
  if (music.src !== src) return;
  if (!st.connected) { renderSignIn(src, st); return; }
  if (src === "spotify" && st.premium !== false) sdkLoad(); // get the player ready for the first song
  browseMusic(tab().dir, true);
}

function setHead({ title, back = false, playAll = false, signOut = false }) {
  $("#lib-title").textContent = title;
  $("#lib-back").hidden = !back;
  $("#lib-play-all").hidden = $("#lib-shuffle-all").hidden = !playAll;
  const so = $("#lib-signout");
  so.hidden = !signOut;
  so.textContent = "Sign out";
  so.classList.remove("confirm");
}

function renderSignIn(src, st) {
  const list = $("#lib-list"), name = SOURCES[src].name;
  setHead({ title: name });
  tab().listing = null;
  let body;
  music.signingIn = !!st.signing_in;
  if (st.signing_in) {
    body = `<h3>Signing in to ${name}…</h3>
      <p>${name}'s sign-in page is open on the screen. Its <b>keyboard button</b> (bottom right) opens an on-screen
      keyboard; <b>Cancel</b> (top right) comes back here. Your music shows up here once you're signed in.</p>
      <button class="cta ghost" data-act="cancel">Cancel</button>`;
    music.signinTimer = setTimeout(() => { if (music.src === src && state.view === "music") showSource(src); }, 2000);
  } else if (src === "soundcloud") {
    // Set up from a computer: SoundCloud's sign-in blocks the touchscreen (captcha), so the client ID is
    // pasted on a setup page instead. Check back regularly and show the music once it's saved.
    const urls = (st.setup_urls || []).map((u) => `<code>${esc(u)}</code>`).join(" or ");
    body = `<h3>Set up SoundCloud from a computer</h3>
      <p>On a computer on the same network, open ${urls || "the setup page (server.setup_port in config.json is off)"}
      and paste the SoundCloud client ID and your profile address. Your music shows up here once it's saved.</p>`;
    music.signinTimer = setTimeout(() => { if (music.src === src && state.view === "music") showSource(src); }, 4000);
  } else if (src === "spotify" && !st.configured) {
    body = `<h3>Spotify needs a one-time setup</h3>
      <ol>
        <li>Create an app at <b>developer.spotify.com/dashboard</b> (tick Web API and Web Playback SDK).</li>
        <li>Add this Redirect URI to the app: <code>${esc(st.redirect_uri || "")}</code></li>
        <li>On a computer on the same network, enter the app's Client ID and Client Secret on the settings page:
          ${(st.setup_urls || []).map((u) => `<code>${esc(u)}</code>`).join(" or ") || "(server.setup_port in config.json is off)"}</li>
      </ol>
      <p class="note">Playing music needs Spotify Premium.</p>`;
    // Check back regularly, so Sign in appears once the settings page has saved the app's details.
    music.signinTimer = setTimeout(() => { if (music.src === src && state.view === "music") showSource(src); }, 4000);
  } else {
    const what = src === "spotify" ? "your playlists and liked songs" : "your likes and playlists";
    body = `<h3>Connect ${name}</h3>
      <p>Sign in to play ${what}. ${name}'s sign-in page opens on the screen and closes by itself when you're done.</p>
      <button class="cta ${src}" data-act="signin">Sign in to ${name}</button>
      ${src === "spotify" ? `<p class="note">Needs Spotify Premium.</p>` : ""}`;
  }
  const err = st.error && !st.signing_in ? `<p class="err">${esc(st.error)}</p>` : "";
  list.innerHTML = `<div class="signin">${body}${err}</div>`;
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function browseMusic(dir, keepScroll = false) {
  const src = music.src, T = tab(), list = $("#lib-list");
  const req = (T.req = (T.req || 0) + 1);
  const stale = () => music.src !== src || T.req !== req; // switched tabs or opened something else meanwhile
  if (T.listing) T.scroll[T.listing.path] = list.scrollTop;
  if (!T.listing || T.listing.path !== dir) list.innerHTML = `<div class="msg">Loading…</div>`;
  const show = (L, scroll) => { T.listing = L; T.dir = L.path; renderLibrary(); list.scrollTop = scroll; };
  // SoundCloud / Spotify: show the copy saved last time straight away, then refresh it from the service.
  let cached = null;
  if (src !== "files") {
    try { cached = await getJSON(SOURCES[src].api + "/browse?cached=1&path=" + enc(dir)); } catch { /* not cached yet */ }
    if (stale()) return;
    if (cached) show(cached, T.scroll[cached.path] || 0);
  }
  let L;
  try {
    L = await getJSON(SOURCES[src].api + "/browse?path=" + enc(dir));
  } catch (e) {
    if (stale()) return;
    if (e.status === 401) { showSource(src); return; } // signed out meanwhile -> sign-in screen
    if (cached) return; // keep showing the saved copy
    if (dir) return browseMusic("");
    setHead({ title: SOURCES[src].name, signOut: src !== "files" });
    list.innerHTML = `<div class="msg">${SOURCES[src].name} unavailable<br><small>${esc(e.message)}</small></div>`;
    return;
  }
  if (stale()) return;
  if (cached) {
    // Only redraw if something changed, and keep the list where it's been scrolled to.
    if (JSON.stringify(cached) !== JSON.stringify(L)) show(L, list.scrollTop);
    return;
  }
  show(L, keepScroll || T.scroll[L.path] ? T.scroll[L.path] || 0 : 0);
  if (L.partial) {
    const dirNow = T.dir;
    setTimeout(() => { if (state.view === "music" && music.src === src && T.dir === dirNow) browseMusic(dirNow, true); }, 3000);
  }
}

function renderLibrary() {
  const L = tab().listing, list = $("#lib-list"), files = music.src === "files";
  if (!L) return;
  const empty = !L.folders.length && !L.tracks.length;
  setHead({
    title: L.path || !files ? L.name : "Music",
    back: !!L.path,
    playAll: files ? !empty : L.tracks.length > 0,
    signOut: !files && !L.path,
  });
  if (L.missing) { list.innerHTML = `<div class="msg">No Music folder found<br><small>${esc(L.root)}</small></div>`; return; }
  if (empty) {
    list.innerHTML = files
      ? `<div class="msg">No music files here<br><small>${esc(L.root)}${L.path ? "/" + esc(L.path) : ""}</small></div>`
      : `<div class="msg">Nothing here yet</div>`;
    return;
  }
  const cur = curTrack();
  const folderIcon = (f) => (files ? ICON_FOLDER : /^(likes|liked)$/.test(f.path) ? ICON_HEART : ICON_LIST);
  // Cover thumbnail over the icon (the icon shows if there's no picture); a speaker badge on the current song.
  const thumb = (icon, url, now = false) => `<div class="lib-thumb">${icon}${url ? `<img src="${esc(url)}" loading="lazy" fetchpriority="low" decoding="async" alt="">` : ""}${
    now ? `<span class="lib-now">${ICON_PLAYING}</span>` : ""}</div>`;
  const html =
    L.folders.map((f) => `<div class="lib-row folder${files ? "" : " " + music.src}" data-dir="${esc(f.path)}">${thumb(folderIcon(f), thumbUrl(f))}
      <div class="lib-main"><div class="lib-name">${esc(f.name)}</div></div>
      <div class="lib-meta">${f.count} song${f.count === 1 ? "" : "s"}</div></div>`).join("") +
    L.tracks.map((t, i) => `<div class="lib-row track${cur && cur.path === t.path ? " current" : ""}" data-i="${i}">
      ${thumb(ICON_NOTE, thumbUrl(t, files), !!cur && cur.path === t.path)}
      <div class="lib-main"><div class="lib-name">${esc(t.title)}</div>
        ${t.artist || t.album ? `<div class="lib-sub">${esc([t.artist, t.album].filter(Boolean).join(" · "))}</div>` : ""}</div>
      <div class="lib-meta">${t.duration ? fmtDur(t.duration) : ""}</div></div>`).join("");
  // Same rows already on screen (and nothing else drawn there since): leave them.
  if (list._html === html && list._first && list._first === list.firstElementChild) return;
  list.innerHTML = html;
  list._html = html;
  list._first = list.firstElementChild;
}

// The playing song changed: move the highlight and speaker badge instead of redrawing the list.
function markCurrent() {
  const L = tab().listing, cur = curTrack(), list = $("#lib-list");
  if (!L || list._first !== list.firstElementChild) return;
  list.querySelectorAll(".lib-row.track").forEach((row) => {
    const on = !!cur && L.tracks[row.dataset.i]?.path === cur.path;
    if (row.classList.contains("current") === on) return;
    row.classList.toggle("current", on);
    const th = row.querySelector(".lib-thumb"), badge = th?.querySelector(".lib-now");
    if (on && th && !badge) th.insertAdjacentHTML("beforeend", `<span class="lib-now">${ICON_PLAYING}</span>`);
    if (!on) badge?.remove();
  });
  list._html = null; // rows differ from the last full draw now
}

/* ----- queue + playback ----- */
function playList(tracks, start = 0) {
  if (!tracks.length) return;
  music.original = tracks;
  if (music.shuffle) {
    const first = start == null ? null : tracks[start];
    const rest = shuffled(tracks.filter((t) => t !== first));
    music.queue = first ? [first, ...rest] : rest;
    music.index = 0;
  } else {
    music.queue = tracks;
    music.index = start ?? 0;
  }
  music.errors = 0;
  loadTrack(true);
}

function setArt(t) {
  const url = artUrl(t);
  $("#music-btn").classList.remove("has-art");
  for (const img of [$("#np-img"), $("#music-art")]) {
    img.hidden = true;
    if (url) img.src = url; else img.removeAttribute("src");
  }
}

function loadTrack(autoplay) {
  const t = curTrack();
  if (!t) return;
  music.converting = false;
  detachHls();
  if (isSpot(t)) {
    // Silence the local player, then hand over to Spotify.
    if (audio.getAttribute("src")) { audio.pause(); audio.removeAttribute("src"); audio.load(); }
    music.startT = null;
    startSpotify(t);
  } else {
    if (spot.timer || !spot.paused) { spot.done = true; spotControl("pause", {}, true); }
    music.startT = { t0: performance.now(), name: t.path.split("/").pop() };
    if (sourceOf(t) === "soundcloud") {
      audio.pause();
      startSoundCloud(t, autoplay);
    } else {
      audio.src = "/api/music/stream?path=" + enc(t.path);
      if (autoplay) audio.play().catch(() => {});
    }
  }
  renderNowPlaying();
  markCurrent();
  setArt(t);
  if (sourceOf(t) === "files" && !t.infoLoaded) {
    getJSON("/api/music/info?path=" + enc(t.path)).then((info) => {
      Object.assign(t, info, { infoLoaded: true });
      if (curTrack() === t) renderNowPlaying();
    }).catch(() => {});
  }
}

function renderNowPlaying() {
  const t = curTrack();
  $("#np-title").textContent = t ? t.title : "Nothing playing";
  $("#np-artist").textContent = t ? [t.artist, t.album].filter(Boolean).join(" · ") : "Pick a song or tap Shuffle";
  const playing = !!t && !player.paused;
  $("#mc-play").classList.toggle("playing", playing);
  // Home screen music button: cover art + song while playing (and for 5 minutes after pausing),
  // then it goes back to the plain "Play music" design.
  const active = playing || (!!t && ppLingerLeft() > 0);
  music.homeActive = active;
  const btn = $("#music-btn");
  btn.classList.toggle("has-track", active);
  btn.classList.toggle("paused", active && !playing);
  // Artist (SoundCloud: the account it was posted under when there is no artist); nothing if neither is known.
  $("#music-btn-label").textContent = active ? t.artist || "" : "Play music";
  $("#music-btn-sub").textContent = active ? t.title : "";
  // Corner play/pause: pause while playing, play while paused, gone when the button resets.
  $("#music-pp").hidden = !active;
  $("#music-pp").classList.toggle("playing", playing);
  for (const s of ["spotify", "soundcloud", "files"]) $("#music-pp").classList.toggle("src-" + s, !!t && sourceOf(t) === s);
  $("#mc-shuffle").classList.toggle("on", music.shuffle);
  $("#mc-repeat").classList.toggle("on", music.repeat !== "off");
  $("#mc-repeat").classList.toggle("one", music.repeat === "one");
  renderProgress();
}

const ppLingerLeft = () => (music.pausedAt && player.paused ? PP_LINGER_MS - (Date.now() - music.pausedAt) : 0);

// Called every second while paused: once the 5 minutes are up, reset the home-screen music button.
function checkPauseExpiry() {
  if (music.homeActive && player.paused && ppLingerLeft() <= 0) renderNowPlaying();
}

function renderProgress(frac) {
  const d = player.duration;
  if (frac == null) frac = isFinite(d) && d > 0 ? Math.min(1, player.time / d) : 0;
  $("#np-fill").style.width = frac * 100 + "%";
  $("#np-knob").style.left = frac * 100 + "%";
  $("#np-pos").textContent = fmtDur(isFinite(d) ? frac * d : 0);
  $("#np-dur").textContent = fmtDur(isFinite(d) ? d : curTrack()?.duration || 0);
}

function nextTrack(auto = false) {
  if (music.upNext.length) {
    // Next queued song: slot it in after the current one, so Previous can come back to it.
    const t = music.upNext.shift();
    music.queue.splice(music.index + 1, 0, t);
    music.index++;
    music.errors = 0;
    renderQueue();
    loadTrack(true);
    return;
  }
  if (!music.queue.length) return;
  if (music.index + 1 < music.queue.length) music.index++;
  else if (music.repeat === "all" || !auto) {
    if (music.shuffle && music.repeat === "all") music.queue = shuffled(music.original);
    music.index = 0;
  } else {
    // End of the queue: stop.
    if (isSpot()) { spot.done = true; spotControl("pause", {}, true); spot.pos = 0; }
    else { audio.pause(); audio.currentTime = 0; }
    renderNowPlaying();
    return;
  }
  loadTrack(true);
}
function prevTrack() {
  if (!music.queue.length) return;
  if (player.time > 3 || music.index === 0) {
    if (isSpot() && spot.done) { loadTrack(true); return; }
    player.seek(0);
    player.play();
    return;
  }
  music.index--;
  loadTrack(true);
}
function togglePlay() {
  if (!curTrack()) { if (music.upNext.length) nextTrack(); else shuffleFolder(); return; }
  if (isSpot() && spot.done) { loadTrack(true); return; } // finished or failed: start the song again
  if (player.paused) player.play(); else player.pause();
}
async function folderTracks() {
  if (music.src === "files") return (await getJSON("/api/music/all?path=" + enc(tab().dir))).tracks;
  return (tab().listing?.tracks || []).map((t) => ({ ...t }));
}
async function shuffleFolder() {
  music.shuffle = true;
  try { playList(await folderTracks(), null); } catch { /* ignore */ }
  renderNowPlaying();
}
async function playAllFolder() {
  music.shuffle = false;
  try { playList(await folderTracks(), 0); } catch { /* ignore */ }
}

/* ----- <audio> element events (files and SoundCloud) ----- */
audio.addEventListener("play", () => { if (!isSpot()) onPlay(); });
audio.addEventListener("pause", () => { if (!isSpot()) onPause(); });
audio.addEventListener("playing", () => {
  if (isSpot()) return;
  music.errors = 0;
  // Report slow starts to the server log (journalctl -u home-display) to see where the time goes.
  const s = music.startT;
  if (s) {
    music.startT = null;
    const total = performance.now() - s.t0;
    if (total > 1500) {
      const sec = (v) => (v == null ? "?" : (v / 1000).toFixed(1) + "s");
      reportError(`Music slow start: "${s.name}" took ${sec(total)} to play ` +
        `(metadata ${sec(s.meta)}, can-play ${sec(s.canplay)}, converted on server: ${s.converted ? "yes" : "no"}, ` +
        `audio warm-up: ${audioWarm.state})`);
    }
  }
});
audio.addEventListener("loadedmetadata", () => { if (music.startT) music.startT.meta ??= performance.now() - music.startT.t0; if (!isSpot()) renderProgress(); });
audio.addEventListener("canplay", () => { if (music.startT) music.startT.canplay ??= performance.now() - music.startT.t0; });
audio.addEventListener("timeupdate", () => { if (!music.seeking && !isSpot()) renderProgress(); });
audio.addEventListener("ended", () => { if (!isSpot()) onEnded(); });
audio.addEventListener("error", () => {
  const t = curTrack();
  if (!t || isSpot() || hls || !audio.getAttribute("src")) return; // hls.js reports its own errors
  // Local file the browser couldn't decode: ask the server to convert it (needs ffmpeg), then skip it.
  if (sourceOf(t) === "files" && !music.converting && !/\.aiff?c?$/i.test(t.path)) {
    music.converting = true;
    if (music.startT) music.startT.converted = true;
    audio.src = "/api/music/stream?convert=1&path=" + enc(t.path);
    audio.play().catch(() => {});
    return;
  }
  skipTrack(t, sourceOf(t) === "soundcloud" ? "Can't play this track" : "Can't play this file");
});

/* ----- input ----- */
$("#music-btn").addEventListener("click", () => setView("music"));
$("#music-pp").addEventListener("click", togglePlay);
$("#lib-tabs").addEventListener("click", (ev) => {
  const b = ev.target.closest(".lib-tab");
  if (b && b.dataset.src !== music.src) showSource(b.dataset.src);
});
$("#lib-back").addEventListener("click", () => {
  const dir = tab().dir;
  if (music.src !== "files") { browseMusic(""); return; }
  browseMusic(dir.includes("/") ? dir.slice(0, dir.lastIndexOf("/")) : "");
});
$("#lib-signout").addEventListener("click", async (ev) => {
  const b = ev.currentTarget;
  if (!b.classList.contains("confirm")) { // two taps, so a stray touch doesn't sign out
    b.classList.add("confirm");
    b.textContent = "Tap to confirm";
    setTimeout(() => { b.classList.remove("confirm"); b.textContent = "Sign out"; }, 3000);
    return;
  }
  const src = music.src;
  if (src === "spotify" && isSpot()) { spot.done = true; spotControl("pause", {}, true); }
  try { await postJSON(SOURCES[src].api + "/signout"); } catch { /* ignore */ }
  music.tabs[src] = { dir: "", listing: null, scroll: {} };
  showSource(src);
});
$("#lib-list").addEventListener("click", async (ev) => {
  const act = ev.target.closest("[data-act]");
  if (act) {
    const src = music.src;
    if (act.dataset.act === "cancel") {
      postJSON(SOURCES[src].api + "/cancel").catch(() => {});
      setTimeout(() => showSource(src), 800);
      return;
    }
    try {
      await postJSON(SOURCES[src].api + "/signin");
    } catch (e) {
      renderSignIn(src, { configured: true, error: e.message });
      return;
    }
    setTimeout(() => showSource(src), 300);
    return;
  }
  const row = ev.target.closest(".lib-row");
  if (!row) return;
  if (longPress.fired) { longPress.fired = false; return; } // the hold already queued it
  if (row.dataset.dir != null) { browseMusic(row.dataset.dir); return; }
  const tracks = tab().listing.tracks.map((t) => ({ ...t, infoLoaded: true }));
  playList(tracks, Number(row.dataset.i));
});
/* ----- Up-next queue: hold a song to add it; the queue button opens a list to reorder or remove ----- */
const LONG_PRESS_MS = 500;
const longPress = { timer: null, fired: false, x: 0, y: 0 };
const SRC_LABEL = { files: "File", soundcloud: "SoundCloud", spotify: "Spotify" };
let queueSeq = 0;

function addToQueue(t) {
  music.upNext.push({ ...t, infoLoaded: true, qid: ++queueSeq });
  renderQueue();
  const b = $("#mc-queue");
  b.classList.remove("bump");
  void b.offsetWidth; // restart the animation
  b.classList.add("bump");
}
$("#lib-list").addEventListener("pointerdown", (ev) => {
  const row = ev.target.closest(".lib-row.track");
  longPress.fired = false;
  if (!row) return;
  longPress.x = ev.clientX; longPress.y = ev.clientY;
  clearTimeout(longPress.timer);
  longPress.timer = setTimeout(() => {
    const t = tab().listing?.tracks[Number(row.dataset.i)];
    if (!t) return;
    longPress.fired = true;
    addToQueue(t);
    // Show "Added to queue" in place of the song until the finger lifts.
    longPress.row = row;
    longPress.saved = row.innerHTML;
    row.classList.add("queued");
    row.innerHTML = `<div class="lib-added"><svg viewBox="0 0 24 24"><path d="M5 12.5l4.5 4.5L19 7"/></svg>Added to queue</div>`;
  }, LONG_PRESS_MS);
});
$("#lib-list").addEventListener("pointermove", (ev) => {
  if (Math.hypot(ev.clientX - longPress.x, ev.clientY - longPress.y) > 10) clearTimeout(longPress.timer); // scrolling
});
for (const type of ["pointerup", "pointercancel", "pointerleave"]) {
  $("#lib-list").addEventListener(type, () => clearTimeout(longPress.timer));
}
$("#lib-list").addEventListener("scroll", () => clearTimeout(longPress.timer), { passive: true });
// While "Added to queue" shows, keep the list still; put the song back once the finger lifts.
$("#lib-list").addEventListener("touchmove", (ev) => { if (longPress.row) ev.preventDefault(); }, { passive: false });
function endHold() {
  const { row } = longPress;
  if (!row) return;
  longPress.row = null;
  row.classList.remove("queued");
  row.innerHTML = longPress.saved;
}
for (const type of ["pointerup", "pointercancel", "touchend", "touchcancel"]) document.addEventListener(type, endHold);

function showQueue(open = $("#queue-pop").hidden) {
  $("#queue-pop").hidden = !open;
  $("#mc-queue").classList.toggle("on", open);
  if (open) renderQueue();
}
function renderQueue() {
  const n = music.upNext.length, badge = $("#mc-queue-count");
  badge.textContent = n;
  badge.hidden = !n;
  $("#queue-clear").hidden = !n;
  if ($("#queue-pop").hidden) return;
  $("#queue-title").textContent = n ? `Up next · ${n} song${n === 1 ? "" : "s"}` : "Up next";
  $("#queue-list").innerHTML = n
    ? music.upNext.map((t) => {
        const src = sourceOf(t), url = thumbUrl(t, src === "files");
        return `<div class="q-row" data-qid="${t.qid}">
          <div class="lib-thumb q-thumb">${ICON_NOTE}${url ? `<img src="${esc(url)}" loading="lazy" fetchpriority="low" decoding="async" alt="">` : ""}</div>
          <div class="lib-main"><div class="lib-name">${esc(t.title)}</div>
            <div class="lib-sub"><span class="q-src ${src}">${SRC_LABEL[src]}</span>${esc(t.artist || "")}</div></div>
          <button class="q-remove" aria-label="Remove"><svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg></button>
          <div class="q-handle" aria-label="Drag to reorder"><svg viewBox="0 0 24 24"><path d="M4 8h16M4 12h16M4 16h16"/></svg></div>
        </div>`;
      }).join("")
    : `<div class="msg">Nothing queued.<br><small>Hold a song in the list to add it here.</small></div>`;
}
$("#mc-queue").addEventListener("click", () => showQueue());
$("#queue-close").addEventListener("click", () => showQueue(false));
$("#queue-clear").addEventListener("click", () => { music.upNext = []; renderQueue(); });
$("#queue-list").addEventListener("click", (ev) => {
  const rm = ev.target.closest(".q-remove");
  if (!rm) return;
  const qid = Number(rm.closest(".q-row").dataset.qid);
  music.upNext = music.upNext.filter((t) => t.qid !== qid);
  renderQueue();
});
$("#queue-list").addEventListener("error", (ev) => { if (ev.target.tagName === "IMG") ev.target.remove(); }, true);

// Drag a row by its handle: the row follows the finger and the others make room; the order is saved on release.
(() => {
  const list = $("#queue-list");
  let drag = null;
  list.addEventListener("pointerdown", (ev) => {
    const handle = ev.target.closest(".q-handle");
    if (!handle) return;
    ev.preventDefault();
    const row = handle.closest(".q-row");
    handle.setPointerCapture(ev.pointerId);
    drag = { row, startY: ev.clientY, startTop: row.offsetTop, scroll: list.scrollTop };
    row.classList.add("dragging");
  });
  list.addEventListener("pointermove", (ev) => {
    if (!drag) return;
    const { row } = drag;
    // Scroll when dragging near the top or bottom edge.
    const r = list.getBoundingClientRect();
    if (ev.clientY < r.top + 30) list.scrollTop -= 8;
    else if (ev.clientY > r.bottom - 30) list.scrollTop += 8;
    // Where the dragged row's middle is now (in list coordinates); move it past any row it has crossed.
    const top = drag.startTop + ev.clientY - drag.startY + (list.scrollTop - drag.scroll);
    const mid = top + row.offsetHeight / 2;
    const prev = row.previousElementSibling, next = row.nextElementSibling;
    if (prev && mid < prev.offsetTop + prev.offsetHeight / 2) list.insertBefore(row, prev);
    else if (next && mid > next.offsetTop + next.offsetHeight / 2) list.insertBefore(next, row);
    row.style.transform = `translateY(${top - row.offsetTop}px)`;
  });
  const end = () => {
    if (!drag) return;
    drag.row.classList.remove("dragging");
    drag.row.style.transform = "";
    drag = null;
    const byId = new Map(music.upNext.map((t) => [t.qid, t]));
    music.upNext = [...list.querySelectorAll(".q-row")].map((el) => byId.get(Number(el.dataset.qid))).filter(Boolean);
    renderQueue();
  };
  list.addEventListener("pointerup", end);
  list.addEventListener("pointercancel", end);
})();

// A cover that can't be loaded: drop it so the icon underneath shows.
$("#lib-list").addEventListener("error", (ev) => { if (ev.target.tagName === "IMG") ev.target.remove(); }, true);
$("#lib-play-all").addEventListener("click", playAllFolder);
$("#lib-shuffle-all").addEventListener("click", shuffleFolder);
$("#mc-play").addEventListener("click", togglePlay);
$("#mc-next").addEventListener("click", () => nextTrack(false));
$("#mc-prev").addEventListener("click", prevTrack);
$("#mc-shuffle").addEventListener("click", () => {
  music.shuffle = !music.shuffle;
  const cur = curTrack();
  if (cur) {
    if (music.shuffle) { music.queue = [cur, ...shuffled(music.original.filter((t) => t !== cur))]; music.index = 0; }
    else { music.queue = music.original; music.index = Math.max(0, music.original.indexOf(cur)); }
  }
  renderNowPlaying();
});
$("#mc-repeat").addEventListener("click", () => {
  music.repeat = { off: "all", all: "one", one: "off" }[music.repeat];
  renderNowPlaying();
});

// Volume (remembered on this device; also sent to the Spotify player)
(function setupVolume() {
  const track = $("#mc-volume");
  let vol = 80, dragging = false;
  try { const v = Number(localStorage.getItem("music-volume")); if (v >= 0 && v <= 100 && localStorage.getItem("music-volume") != null) vol = v; } catch { /* storage unavailable */ }
  const apply = (save) => {
    music.volume = vol;
    audio.volume = vol / 100;
    $("#vol-fill").style.width = vol + "%";
    $("#vol-knob").style.left = vol + "%";
    if (save) {
      try { localStorage.setItem("music-volume", String(vol)); } catch { /* ignore */ }
      if (isSpot() && !spot.done) spotControl("volume", { volume: vol / 100 });
    }
  };
  const setFrom = (e) => {
    const r = $(".vol-bar", track).getBoundingClientRect();
    vol = Math.round(Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)) * 100);
    apply(false);
  };
  track.addEventListener("pointerdown", (e) => { dragging = true; track.setPointerCapture(e.pointerId); setFrom(e); });
  track.addEventListener("pointermove", (e) => { if (dragging) setFrom(e); });
  track.addEventListener("pointerup", () => { dragging = false; apply(true); });
  track.addEventListener("pointercancel", () => { dragging = false; apply(true); });
  apply(false);
})();

// Seek by tapping/dragging the progress bar
(function setupSeek() {
  const bar = $("#np-progress");
  const fracAt = (e) => { const r = $(".np-bar", bar).getBoundingClientRect(); return Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)); };
  bar.addEventListener("pointerdown", (e) => {
    if (!curTrack() || !isFinite(player.duration) || (isSpot() && spot.done)) return;
    music.seeking = true;
    bar.setPointerCapture(e.pointerId);
    renderProgress(fracAt(e));
  });
  bar.addEventListener("pointermove", (e) => { if (music.seeking) renderProgress(fracAt(e)); });
  const end = (e) => {
    if (!music.seeking) return;
    music.seeking = false;
    if (isFinite(player.duration)) player.seek(fracAt(e) * player.duration);
  };
  bar.addEventListener("pointerup", end);
  bar.addEventListener("pointercancel", () => { music.seeking = false; renderProgress(); });
})();
$("#np-img").addEventListener("load", (e) => { e.target.hidden = false; });
$("#np-img").addEventListener("error", (e) => { e.target.hidden = true; });
$("#music-art").addEventListener("load", (e) => { e.target.hidden = false; $("#music-btn").classList.add("has-art"); });
$("#music-art").addEventListener("error", (e) => { e.target.hidden = true; $("#music-btn").classList.remove("has-art"); });

/* ---------- main loop ---------- */
function tick() {
  const now = new Date();
  if (now.getMinutes() !== state.lastMinute) {
    state.lastMinute = now.getMinutes();
    renderClock();
    renderAgenda(); // updates past / "NOW" markers
    if (state.view === "week") renderWeek();

    const today = dayKey(now);
    if (state.lastDay && state.lastDay !== today) { loadWeather(); loadCalendar(); }
    state.lastDay = today;

    // Reload once a night to keep a long-running kiosk browser fresh.
    if (now.getHours() === 3 && now.getMinutes() === 30 && Date.now() - state.loadedAt > 3600e3) location.reload();
  }
  if (music.pausedAt) checkPauseExpiry();
  const idle = (Date.now() - state.lastTouch) / 1000;
  const popupOpen = !$("#overlay").hidden || !$("#settings-overlay").hidden;
  if (idle > state.settings.idle_return_seconds && !music.signingIn && (state.view !== "home" || popupOpen)) {
    closeOverlay();
    if (typeof closeSettings === "function") closeSettings(); // unsaved changes are dropped
    setView("home");
  }
}

(async function init() {
  await loadSettings();
  // Signed in to Spotify: start its player now, so the display shows up as a speaker in Spotify apps.
  getJSON("/api/spotify/status").then((st) => { if (st.connected && st.premium !== false) sdkLoad(); }).catch(() => {});
  renderLegend();
  warmAudio();
  if (["week", "music"].includes(params.get("view"))) setView(params.get("view"));
  tick();
  setInterval(tick, 1000);
  loadWeather();
  loadCalendar();
  setInterval(loadWeather, POLL_MS);
  setInterval(loadCalendar, POLL_MS);
})();
