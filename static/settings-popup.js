"use strict";
/* Settings popup: the gear button on the home screen.
   Built from the field list the server sends (app/settings.py FIELDS, scope "display"), so a new setting
   there shows up here without changes to this file. The web settings page (static/settings.js) is built
   from the same list; settings only for the web page (calendars, Spotify, SoundCloud) aren't sent here.
   Text fields use the on-screen keyboard (static/vkeyboard.js, embedded mode).
   Also notices settings saved on the web page (GET /api/settings "version") and redraws the dashboard.
   Uses $, esc, getJSON, state, closeOverlay and the render/load functions from app.js. */

const setp = { schema: null, saved: {}, draft: {}, errors: {}, urls: [], busy: false, msg: "" };
// Colors offered for color settings (the current color is added if it's not one of these)
const SETTINGS_SWATCHES = ["#0894D4", "#3B82F6", "#6366F1", "#995BD5", "#E0457B", "#E5484D", "#F5A524", "#F2C94C", "#30A46C", "#12A594", "#8C97AA"];

const setpField = (key) => setp.schema.fields.find((f) => f.key === key);
const setpChanges = () => Object.fromEntries(setp.schema.fields
  .filter((f) => JSON.stringify(setp.draft[f.key] ?? null) !== JSON.stringify(setp.saved[f.key] ?? null))
  .map((f) => [f.key, setp.draft[f.key]]));

async function openSettings() {
  closeOverlay();
  setp.schema = null;
  setp.errors = {};
  setp.msg = "";
  $("#settings-overlay").hidden = false;
  renderSettings();
  try {
    const j = await getJSON("/api/settings/edit");
    setp.schema = j.schema;
    setp.saved = j.values;
    setp.draft = JSON.parse(JSON.stringify(j.values));
    setp.urls = j.status?.web_urls || [];
  } catch (e) {
    setp.msg = "Couldn't load the settings: " + e.message;
  }
  renderSettings();
}

function closeSettings() {
  if (window.hdKeyboard) window.hdKeyboard.hide();
  $("#settings-overlay").hidden = true;
}

/* ---------- drawing ---------- */
function fmtSettingNumber(f, v) {
  if (f.unit === "s" && v >= 60) return `${+(v / 60).toFixed(1)} min`;
  return `${v}${f.unit ? " " + f.unit : ""}`;
}

function settingControl(f) {
  const v = setp.draft[f.key];
  switch (f.type) {
    case "bool":
      return `<button class="st-switch${v ? " on" : ""}" data-act="toggle" aria-pressed="${!!v}"><i></i></button>`;
    case "choice":
      return `<div class="st-seg">${f.options.map(([val, label]) =>
        `<button class="${val === v ? "sel" : ""}" data-act="choose" data-val="${esc(val)}">${esc(label)}</button>`).join("")}</div>`;
    case "number":
      return `<div class="st-step"><button data-act="step" data-dir="-1" ${v <= f.min ? "disabled" : ""}>−</button>
        <span class="st-val">${esc(fmtSettingNumber(f, v))}</span>
        <button data-act="step" data-dir="1" ${v >= f.max ? "disabled" : ""}>+</button></div>`;
    case "time": {
      const [h, m] = String(v || "00:00").split(":");
      return `<div class="st-step"><button data-act="time" data-part="h" data-dir="-1">−</button>
        <span class="st-val st-time">${esc(h)}<b>:</b>${esc(m)}</span>
        <button data-act="time" data-part="h" data-dir="1">+</button>
        <span class="st-time-sep">hr</span>
        <button data-act="time" data-part="m" data-dir="-1">−</button>
        <button data-act="time" data-part="m" data-dir="1">+</button><span class="st-time-sep">min</span></div>`;
    }
    case "color": {
      const list = SETTINGS_SWATCHES.includes(v) || !v ? SETTINGS_SWATCHES : [v, ...SETTINGS_SWATCHES];
      return `<div class="st-swatches">${list.map((c) =>
        `<button class="st-swatch${c === v ? " sel" : ""}" style="--c:${esc(c)}" data-act="color" data-val="${esc(c)}"></button>`).join("")}</div>`;
    }
    case "text":
      return `<input class="st-text" type="text" spellcheck="false" autocomplete="off" value="${esc(v)}">`;
    default:
      return `<span class="st-note">Change this on the settings page</span>`;
  }
}

function settingRow(f) {
  const err = setp.errors[f.key];
  return `<div class="st-row${err ? " invalid" : ""}" data-key="${esc(f.key)}">
    <div class="st-label">${esc(f.label)}${f.help ? `<small>${esc(f.help)}</small>` : ""}</div>
    <div class="st-ctl">${settingControl(f)}</div>
    ${err ? `<div class="st-err">${esc(err)}</div>` : ""}</div>`;
}

function renderSettingRow(key) {
  const row = document.querySelector(`#settings-sheet .st-row[data-key="${CSS.escape(key)}"]`);
  if (row) row.outerHTML = settingRow(setpField(key));
  renderSettingsHead();
}

function renderSettingsHead() {
  const n = setp.schema ? Object.keys(setpChanges()).length : 0;
  const save = $("#settings-save");
  if (save) { save.disabled = !n || setp.busy; save.textContent = setp.busy ? "Saving…" : "Save"; }
  const msg = $("#settings-msg");
  if (msg) msg.textContent = setp.msg;
}

function renderSettings() {
  const s = setp.schema;
  let body = `<div class="msg">Loading…</div>`;
  if (s) {
    body = s.sections.map((sec) => {
      const own = s.fields.filter((f) => f.section === sec.id);
      return own.length ? `<div class="st-section"><div class="st-title">${esc(sec.title)}</div>${own.map(settingRow).join("")}</div>` : "";
    }).join("");
    body += `<div class="st-more">Calendars, Spotify and SoundCloud are set up from a computer on the same network: open
      ${setp.urls.length ? setp.urls.map((u) => `<code>${esc(u)}</code>`).join(" or ") : "the settings page (server.setup_port in config.json is off)"}</div>`;
  }
  $("#settings-sheet").innerHTML = `
    <div class="sheet-head">
      <div class="sheet-title">Settings</div>
      <div class="st-msg" id="settings-msg"></div>
      <button class="sheet-close" data-act="close">Cancel</button>
      <button class="st-save" id="settings-save" data-act="save" disabled>Save</button>
    </div>
    <div class="sheet-body st-body" id="settings-body">${body}</div>`;
  renderSettingsHead();
}

/* ---------- editing ---------- */
function editSetting(btn) {
  const key = btn.closest(".st-row")?.dataset.key, f = key && setpField(key);
  if (!f) return;
  const v = setp.draft[key], dir = Number(btn.dataset.dir);
  switch (btn.dataset.act) {
    case "toggle": setp.draft[key] = !v; break;
    case "choose": setp.draft[key] = btn.dataset.val; break;
    case "color": setp.draft[key] = btn.dataset.val; break;
    case "step": {
      const step = f.step || 1;
      setp.draft[key] = Math.min(f.max, Math.max(f.min, Math.round((v + dir * step) / step) * step));
      break;
    }
    case "time": {
      let [h, m] = String(v || "00:00").split(":").map(Number);
      if (btn.dataset.part === "h") h = (h + dir + 24) % 24;
      else { m = (Math.round(m / 5) * 5 + dir * 5 + 60) % 60; }
      setp.draft[key] = `${pad(h)}:${pad(m)}`;
      break;
    }
    default: return;
  }
  delete setp.errors[key];
  setp.msg = "";
  renderSettingRow(key);
}

async function saveSettings() {
  const values = setpChanges();
  if (!Object.keys(values).length || setp.busy) return;
  if (window.hdKeyboard) window.hdKeyboard.hide();
  setp.busy = true;
  setp.msg = "";
  renderSettingsHead();
  try {
    const r = await fetch("/api/settings/edit", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ values }),
    });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) {
      setp.errors = j.errors || {};
      setp.msg = j.error || `${r.status} ${r.statusText}`;
    } else {
      setp.saved = j.values;
      setp.errors = {};
      closeSettings();
      checkSettings(); // redraw the dashboard with the new settings
    }
  } catch (e) {
    setp.msg = "Couldn't save: " + e.message;
  } finally {
    setp.busy = false;
  }
  if (!$("#settings-overlay").hidden) {
    renderSettings();
    document.querySelector("#settings-sheet .invalid")?.scrollIntoView({ block: "center" });
  }
}

$("#tool-settings").addEventListener("click", openSettings);
$("#settings-overlay").addEventListener("click", (e) => {
  if (e.target.id === "settings-overlay") { closeSettings(); return; }
  const btn = e.target.closest("button[data-act]");
  if (!btn || btn.disabled) return;
  if (btn.dataset.act === "close") closeSettings();
  else if (btn.dataset.act === "save") saveSettings();
  else editSetting(btn);
});
$("#settings-overlay").addEventListener("input", (e) => {
  const key = e.target.closest(".st-row")?.dataset.key;
  if (!key || !e.target.classList.contains("st-text")) return;
  setp.draft[key] = e.target.value;
  if (setp.errors[key]) { delete setp.errors[key]; e.target.closest(".st-row").classList.remove("invalid"); e.target.closest(".st-row").querySelector(".st-err")?.remove(); }
  renderSettingsHead();
});

/* On-screen keyboard for text fields: open it on focus, and keep the field visible above it. */
$("#settings-overlay").addEventListener("focusin", (e) => {
  if (e.target.classList.contains("st-text") && window.hdKeyboard) window.hdKeyboard.show();
});
$("#settings-overlay").addEventListener("focusout", (e) => {
  if (e.target.classList.contains("st-text") && window.hdKeyboard) setTimeout(() => {
    if (!document.activeElement?.classList.contains("st-text")) window.hdKeyboard.hide();
  }, 0);
});
if (window.hdKeyboard) {
  window.hdKeyboard.onchange = (open) => {
    // The keyboard covers the bottom of the screen: squeeze the popup into the space above it.
    $("#settings-overlay").style.bottom = open ? window.hdKeyboard.height + "px" : "";
    if (open) setTimeout(() => document.activeElement?.scrollIntoView({ block: "center" }), 50);
  };
}

/* ---------- settings changed (here or on the web settings page): redraw ---------- */
async function checkSettings() {
  let s;
  try { s = await getJSON("/api/settings"); } catch { return; }
  if (s.version === state.settings.version) return;
  state.settings = { ...state.settings, ...s };
  renderClock();
  renderLegend();
  renderAgenda();
  renderWeek();
  loadWeather();   // also redraws the hourly strip (12/24-hour times)
  loadCalendar();  // event colors / calendars
}
setInterval(checkSettings, 5000);
