"use strict";
/* Settings page for a computer on your network (static/settings.html, served by app/setup_page.py).
   Built entirely from the field list the server sends (app/settings.py FIELDS), so a new setting there
   shows up here without changes to this file. The touchscreen's Settings popup (static/app.js) is built
   from the same list. */

const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const clone = (v) => JSON.parse(JSON.stringify(v ?? null));
const same = (a, b) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);

const S = { schema: null, saved: {}, draft: {}, secret: {}, status: {}, errors: {}, token: "", busy: false };

async function api(method, body) {
  const r = await fetch("/api/settings/edit", {
    method, cache: "no-store",
    headers: body ? { "Content-Type": "application/json", "X-Settings-Token": S.token } : {},
    body: body ? JSON.stringify(body) : undefined,
  });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) { const e = new Error(j.error || `${r.status} ${r.statusText}`); e.errors = j.errors || {}; throw e; }
  return j;
}

function take(j) {
  S.saved = j.values;
  S.draft = clone(j.values);
  S.secret = {};
  S.status = j.status || {};
}

/* ---------- what changed ---------- */
function changes() {
  const out = {};
  for (const f of S.schema.fields) {
    if (f.type === "password") {
      const s = S.secret[f.key];
      if (s?.remove) out[f.key] = "";
      else if (s?.text?.trim()) out[f.key] = s.text.trim();
    } else if (!same(S.draft[f.key], S.saved[f.key])) out[f.key] = S.draft[f.key];
  }
  return out;
}
function updateBar() {
  const n = Object.keys(changes()).length;
  $("#save").disabled = !n || S.busy;
  $("#revert").disabled = !n || S.busy;
  // "Saved" / errors stay until the next edit
  if (!S.busy && !$("#msg").className) setMsg(n ? `${n} unsaved change${n > 1 ? "s" : ""}` : "");
}
function setMsg(text, cls = "") { $("#msg").textContent = text; $("#msg").className = cls; }

/* ---------- rendering ---------- */
function input(f, value, attrs) {
  // attrs: data-* attributes saying where the value goes
  const v = value ?? "";
  switch (f.type) {
    case "bool": return `<input type="checkbox" ${attrs} ${value ? "checked" : ""}>`;
    case "choice": return `<select ${attrs}>${f.options.map(([val, label]) =>
      `<option value="${esc(val)}" ${val === value ? "selected" : ""}>${esc(label)}</option>`).join("")}</select>`;
    case "number": return `<span class="inline"><input type="number" min="${f.min}" max="${f.max}" step="${f.step || 1}"
      value="${esc(v)}" ${attrs}>${f.unit ? `<span class="muted">${esc(f.unit)}</span>` : ""}</span>`;
    case "time": return `<input type="time" step="60" value="${esc(v)}" ${attrs}>`;
    case "color":
      if (f.optional) return `<span class="inline"><label class="inline muted"><input type="checkbox" ${attrs} data-part="on" ${value ? "checked" : ""}> Use</label>
        <input type="color" value="${esc(value || "#0894D4")}" ${attrs} ${value ? "" : "disabled"}></span>`;
      return `<input type="color" value="${esc(v || "#0894D4")}" ${attrs}>`;
    case "password": {
      const s = S.secret[f.key] || {}, has = value?.set;
      return `<span class="inline"><input type="password" autocomplete="new-password" spellcheck="false"
          placeholder="${has ? "Saved - type to replace" : ""}" value="${esc(s.text || "")}" ${attrs} ${s.remove ? "disabled" : ""}>
        ${has ? `<label class="muted inline"><input type="checkbox" ${attrs} data-part="remove" ${s.remove ? "checked" : ""}> Remove</label>` : ""}</span>`;
    }
    default: return `<input type="text" spellcheck="false" value="${esc(v)}" ${attrs}>`;
  }
}

function fieldRow(f, value, attrs, err) {
  const label = `<label>${esc(f.label)}${f.help ? `<small>${esc(f.help)}</small>` : ""}</label>`;
  return `<div class="field${err ? " invalid" : ""}">${label}<div>${input(f, value, attrs)}</div>
    ${err ? `<div class="err">${esc(err)}</div>` : ""}</div>`;
}

function listField(f) {
  const rows = S.draft[f.key] || [], err = S.errors[f.key];
  return `<div class="field list-field"><div>
    ${rows.map((row, i) => `<div class="list-row">
      <div class="row-head"><span>${esc(row.name || "New")}</span>
        <button class="ghost" data-remove="${esc(f.key)}" data-idx="${i}">Remove</button></div>
      ${f.item.map((sub) => fieldRow(sub, row[sub.key], `data-list="${esc(f.key)}" data-idx="${i}" data-sub="${esc(sub.key)}"`)).join("")}
    </div>`).join("") || `<p class="muted">None yet.</p>`}
    <button class="ghost" data-add="${esc(f.key)}">+ Add</button>
    ${err ? `<div class="err">${esc(err)}</div>` : ""}</div></div>`;
}

function sectionState(id) {
  const st = S.status[id];
  if (!st) return "";
  if (id === "soundcloud") {
    if (st.connected) return `<p class="state ok">Connected as <b>${esc(st.user)}</b>${st.has_token ? " (with your OAuth token)" : ""}</p>`;
    return `<p class="state ${st.error ? "bad" : ""}">Not set up${st.error ? ` - ${esc(st.error)}` : ""}</p>`;
  }
  if (id === "spotify") {
    if (st.connected) return `<p class="state ok">Signed in${st.user ? ` as <b>${esc(st.user)}</b>` : ""}</p>`;
    return `<p class="state">${st.configured ? "Not signed in yet - sign in on the display's Spotify tab" : "Not set up"}</p>`;
  }
  return "";
}

function render() {
  const { sections, fields } = S.schema;
  $("#form").innerHTML = sections.map((sec) => {
    const own = fields.filter((f) => f.section === sec.id);
    if (!own.length) return "";
    return `<section class="panel" id="${esc(sec.id)}"><h2>${esc(sec.title)}</h2>
      ${sec.note ? `<p class="note">${sec.note}</p>` : ""}${sectionState(sec.id)}
      ${own.map((f) => f.type === "list" ? listField(f)
        : fieldRow(f, f.type === "password" ? S.saved[f.key] : S.draft[f.key], `data-key="${esc(f.key)}"`, S.errors[f.key])).join("")}
    </section>`;
  }).join("");
  updateBar();
  if (location.hash && !render.scrolled) { // e.g. /#soundcloud from the display's SoundCloud tab
    render.scrolled = true;
    document.getElementById(location.hash.slice(1))?.scrollIntoView();
  }
}

/* ---------- editing ---------- */
const fieldOf = (key) => S.schema.fields.find((f) => f.key === key);

function readInput(el, f) {
  if (f.type === "bool") return el.checked;
  if (f.type === "number") return el.value === "" ? null : Number(el.value);
  if (f.type === "color") {
    if (f.optional) {
      const box = el.closest(".inline"), on = box.querySelector("[data-part=on]").checked, pick = box.querySelector("input[type=color]");
      pick.disabled = !on;
      return on ? pick.value.toUpperCase() : null;
    }
    return el.value.toUpperCase();
  }
  return el.value;
}

function onEdit(e) {
  const el = e.target;
  if (el.dataset.list) {
    const list = fieldOf(el.dataset.list), sub = list.item.find((s) => s.key === el.dataset.sub);
    const row = S.draft[list.key][Number(el.dataset.idx)];
    row[sub.key] = readInput(el, sub);
    if (sub.key === "name") el.closest(".list-row").querySelector(".row-head span").textContent = row.name || "New";
  } else if (el.dataset.key) {
    const f = fieldOf(el.dataset.key);
    if (f.type === "password") {
      const s = (S.secret[f.key] ||= {});
      if (el.dataset.part === "remove") {
        s.remove = el.checked;
        el.closest(".inline").querySelector("input[type=password]").disabled = el.checked;
      } else s.text = el.value;
    } else S.draft[f.key] = readInput(el, f);
  }
  if ($("#msg").className) setMsg("");
  updateBar();
}
$("#form").addEventListener("input", onEdit);
$("#form").addEventListener("change", onEdit);

$("#form").addEventListener("click", (e) => {
  const add = e.target.closest("[data-add]"), rm = e.target.closest("[data-remove]");
  if (add) {
    const f = fieldOf(add.dataset.add);
    (S.draft[f.key] ||= []).push(Object.fromEntries(f.item.map((s) => [s.key, s.type === "color" ? null : ""])));
    render();
  } else if (rm) {
    S.draft[rm.dataset.remove].splice(Number(rm.dataset.idx), 1);
    render();
  }
});

$("#revert").addEventListener("click", () => { S.draft = clone(S.saved); S.secret = {}; S.errors = {}; setMsg(""); render(); });

$("#save").addEventListener("click", async () => {
  const values = changes();
  if (!Object.keys(values).length) return;
  S.busy = true;
  updateBar();
  setMsg("Saving…");
  try {
    const j = await api("POST", { values });
    take(j);
    S.errors = {};
    render();
    setMsg(j.changed.length ? "Saved" : "Nothing changed", "ok");
  } catch (e) {
    S.errors = e.errors || {};
    render();
    setMsg(e.message, "bad");
    document.querySelector(".invalid")?.scrollIntoView({ block: "center", behavior: "smooth" });
  } finally {
    S.busy = false;
    updateBar();
  }
});

window.addEventListener("beforeunload", (e) => { if (S.schema && Object.keys(changes()).length) e.preventDefault(); });

(async function init() {
  try {
    const [j, t] = await Promise.all([api("GET"), fetch("/api/settings/token", { cache: "no-store" }).then((r) => r.json())]);
    S.token = t.token;
    S.schema = j.schema;
    take(j);
    render();
  } catch (e) {
    $("#form").innerHTML = `<p class="err">Couldn't load the settings: ${esc(e.message)}</p>`;
  }
})();
