/* SPDX-License-Identifier: GPL-3.0-or-later */
"use strict";

/* ---- settings ---------------------------------------------------------- */

const spec = key => S.hello.settings.find(s => s.key === key);
const GROUP = { ch1: "Channel 1", ch2: "Channel 2", ch3: "Channel 3", ch4: "Channel 4", time: "Time", trig: "Trigger", acq: "Acquisition", disp: "Scope display" };
const recorded = () => S.view === "rec";
/* The recording view has the same keys as the scope, but they only change the drawing. */
const now = () => recorded() ? S.rec?.state || {} : S.state;
const frame = () => (recorded() ? S.rec?.frame : S.frame) || { traces: {}, problems: {}, refs: {}, measures: [], decoders: [] };
const get = key => /^[mr]\d\./.test(key) ? S.extra[key] : now()[key];
const unitOf = n => recorded() ? S.rec?.info.channels["ch" + n]?.unit ?? "" : ({ VOLT: "V", AMP: "A", WATT: "W" })[S.state[`ch${n}.unit`]] ?? "";
const inUse = s => Object.entries(s.when).every(([k, v]) => v.includes(S.state[k])) && !S.missing.includes(s.key);
const chanOf = v => Number((/^CHAN(\d)/.exec(v) || [])[1]) || 0;
const levels = () => S.hello.settings.filter(s => s.group === "trig" && s.of && inUse(s)).map(s => ({ s, n: chanOf(S.state[s.of] ?? s.of) })).filter(l => l.n && S.state[l.s.key] !== undefined);
const trigChannel = () => S.hello.settings.filter(s => s.group === "trig" && inUse(s)).map(s => chanOf(S.state[s.key])).find(Boolean) || 0;

function unitFor(s) {
  if (s.unit === "/div") return unitOf(Number(s.group[2])) + "/div";
  if (s.key.endsWith(".offset") && s.group.startsWith("ch")) return unitOf(Number(s.group[2]));
  if (s.of) { const n = chanOf(S.state[s.of] ?? s.of); return n ? unitOf(n) : ""; }
  return s.unit;
}
function shown(key) {
  const s = spec(key), v = get(key);
  if (v === undefined || v === null) return "–";
  if (s.kind === "bool") return v ? "On" : "Off";
  if (s.kind === "memory") return v === "AUTO" ? "Auto" : points(v);
  if (s.kind === "pattern") return v.join(" ");
  if (s.kind === "int") return s.unit === "hex" ? "0x" + v.toString(16).toUpperCase().padStart(2, "0") : v + (s.unit ? " " + s.unit : "");
  if (s.options) return (s.options.find(o => o.value === v) || { label: String(v) }).label;
  if (s.kind === "ratio") return v + "×";
  if (s.unit === "s/div") return si(v, "s/div");
  return si(v, unitFor(s), 4);
}
const points = v => v >= 1e6 ? +(v / 1e6).toPrecision(4) + " Mpts" : v >= 1e3 ? +(v / 1e3).toPrecision(4) + " kpts" : v + " pts";

const putScope = attempt(async (key, value) => {
  S.state[key] = value; S.pending++; paint();
  try { Object.assign(S.state, (await api("set", { key, value })).state); }
  finally { S.pending--; paint(); }
});
function put(key, value) {
  if (/^[mr]\d\./.test(key)) { S.extra[key] = value; return paint(true); }
  if (!recorded()) return putScope(key, value);
  if (key === "time.scale") return zoomRec(value, S.rec.state["time.offset"]);
  if (key === "time.offset") return zoomRec(S.rec.state["time.scale"], value);
  S.rec.state[key] = value; paint(true);
}

function nice(v, dir) {
  const list = [1, 2, 5, 10, 20, 50, 100], e = 10 ** Math.floor(Math.log10(v) + 1e-9), i = list.findIndex(m => m * e >= v * 0.999);
  if (dir < 0) return i > 0 ? list[i - 1] * e : 0.5 * e;
  return list[i] * e > v * 1.001 ? list[i] * e : list[i + 1] * e;
}
/* dir > 0 zooms out: more volts or seconds per division. */
function step(key, dir) {
  const v = get(key);
  if (!(v > 0)) return;
  if (recorded() || /^[mr]/.test(key)) return put(key, Number(nice(v, dir).toPrecision(6)));
  const list = key === "time.scale" ? S.hello.time_steps : S.hello.volt_steps.map(x => x * S.state[key.replace("scale", "ratio")]);
  let i = list.findIndex(x => x >= v * 0.999);
  if (i < 0) i = list.length - 1;
  if (dir > 0 && Math.abs(list[i] - v) > v * 0.001) i--;
  const next = list[Math.min(list.length - 1, Math.max(0, i + dir))];
  if (next !== v) put(key, Number(next.toPrecision(6)));
}

function numberInput(key) {
  const s = spec(key);
  const input = el("input", { value: shown(key), "data-key": key, inputMode: "text", onfocus: () => input.select() });
  const send = () => {
    const v = s.unit === "hex" && /^\s*[0-9a-f]+\s*$/i.test(input.value) ? parseInt(input.value, 16) : parseSI(input.value);
    if (v === null) { toast("Enter a number, for example 20m or 1.5"); input.value = shown(key); }
    else if (input.value !== shown(key)) put(key, v);
  };
  input.onchange = send;
  input.setAttribute("aria-label", s.label);
  return input;
}
const zoomRow = (key, input) => el("div.row", {}, el("button", { "data-key": key + "-", "aria-label": "Zoom in", onclick: () => step(key, -1) }, "−"), input,
  el("button", { "data-key": key + "+", "aria-label": "Zoom out", onclick: () => step(key, 1) }, "+"));

function control(key) {
  const s = spec(key), v = get(key);
  if (s.kind === "bool")
    return el("div.sw", { "data-field": key }, el("span", {}, s.label),
      el("button", { role: "switch", "aria-checked": String(!!v), "aria-label": s.label, "data-key": key, onclick: () => put(key, !v) }));
  let body;
  if (s.kind === "vscale" || s.kind === "tscale") body = zoomRow(key, numberInput(key));
  else if (s.kind === "int") body = numberInput(key);
  else if (s.kind === "pattern")
    body = CH.map(n => el("div.row", {}, el("span", { style: "flex:0 0 34px;align-self:center" }, "CH" + n), el("div.seg", { role: "group", "aria-label": `${s.label}, channel ${n}` }, s.options.map(o =>
      el("button", { style: "padding-inline:5px", "aria-pressed": String(v?.[n - 1] === o.value), "data-key": key + n + o.value, onclick: () => put(key, (v || ["X", "X", "X", "X"]).map((x, i) => i === n - 1 ? o.value : x)) }, o.label)))));
  else if (s.kind === "float")
    body = el("div.row", {}, numberInput(key), (/offset/.test(key) || s.of) &&
      el("button", { "data-key": key + "0", onclick: () => put(key, 0) }, "Zero"));
  else if (s.kind === "ratio" || s.kind === "memory" || s.options.length > 6) {
    const list = s.kind === "ratio" ? S.hello.ratios.map(r => ({ value: r, label: r + "×" }))
      : s.kind === "memory" ? [{ value: "AUTO", label: "Auto" }, ...S.memory.map(m => ({ value: m, label: points(m) }))] : [...s.options];
    if (!list.some(o => o.value === v)) list.push({ value: v, label: String(v) });
    body = el("select", { "data-key": key, "aria-label": s.label, onchange: e => put(key, list[e.target.selectedIndex].value) },
      list.map(o => el("option", { selected: o.value === v }, o.label)));
  } else
    body = el("div.seg", { role: "group", "aria-label": s.label }, s.options.map(o =>
      el("button", { "aria-pressed": String(o.value === v), "data-key": key + "=" + o.value, onclick: () => put(key, o.value) }, o.label)));
  return el("div.f", { "data-field": key }, el("span.l", {}, s.label), body, s.hint && el("small", {}, s.hint));
}

/* ---- scope view -------------------------------------------------------- */

const act = attempt(async name => { await api("action", { name }); });
const running = () => S.status && S.status !== "STOP";
const choose = group => { S.sel = group; paint(true); };

function card(group, title, value, detail, opt = {}) {
  return el(`div.card${S.sel === group ? ".sel" : ""}${opt.off ? ".off" : ""}`, {},
    opt.mark && el("i.mark", { style: "background:" + opt.mark }),
    el("button.pick", { "data-key": "card" + group, "aria-pressed": String(S.sel === group), onclick: () => choose(group) },
      el("span.t", {}, title), el("span.v", {}, value), el("span.d", {}, detail)), opt.foot);
}
const pair = key => el("div.pair", {}, el("button", { "aria-label": "Zoom in", "data-key": "d" + key + "-", onclick: () => step(key, -1) }, "−"),
  el("button", { "aria-label": "Zoom out", "data-key": "d" + key + "+", onclick: () => step(key, 1) }, "+"));

function paintDeck() {
  $("deck").classList.toggle("rec", recorded());
  if (recorded()) return paintRecDeck();
  $("deck").style.gridTemplateColumns = "";
  const st = S.state, on = !!S.conn, val = v => on ? v : "–", det = v => on ? v : "";
  const cards = [el("div.runs", {},
    el("button.big", { disabled: !on, onclick: () => act(running() ? "stop" : "run"), "data-key": "run" }, running() ? "Stop" : "Run"),
    el("button.big", { disabled: !on, onclick: () => act("single"), "data-key": "single" }, "Single"),
    el("button", { disabled: !on, onclick: () => act("force"), "data-key": "force" }, "Force trigger"),
    el("button", { disabled: !on, onclick: () => act("auto"), "data-key": "auto", title: "Let the scope choose its settings" }, "Auto set"))];
  for (const n of CH) {
    const k = `ch${n}.`, shownNow = st[k + "on"];
    const probe = probeOf(n);
    cards.push(card(`ch${n}`, `CH${n}`, val(shownNow ? shown(k + "scale") : "Off"),
      det(shownNow ? [shown(k + "coupling"), st[k + "bandwidth"] === "20M" && "20 MHz", probe ? probe.name : shown(k + "ratio")].filter(Boolean).join(", ") : probe ? probe.name : ""),
      { mark: colour("ch" + n), off: !shownNow, foot: on && (shownNow ? pair(k + "scale") : el("div.pair", {}, el("button", { style: "font-size:15px", "data-key": "on" + n, onclick: () => { S.sel = `ch${n}`; put(k + "on", true); } }, "Show"))) }));
  }
  const lv = levels(), tc = trigChannel(), edge = st["trig.mode"] === "EDGE";
  cards.push(card("time", "Time", val(shown("time.scale")), det("Position " + shown("time.offset")), { foot: on && pair("time.scale") }));
  cards.push(card("trig", "Trigger", val(edge && lv.length ? shown("trig.level") : shown("trig.mode")),
    det([edge ? shown("trig.source") : tc && "CH" + tc, edge ? shown("trig.slope").toLowerCase() : lv.length && lv.map(l => shown(l.s.key)).join(" and "), shown("trig.sweep").toLowerCase()].filter(Boolean).join(", ")), { mark: tc ? colour("ch" + tc) : null }));
  cards.push(card("acq", "Acquisition", val(shown("acq.type")), det(`${shown("acq.memory")}, ${si(st["acq.rate"], "Sa/s")}`)));
  cards.push(card("disp", "Display", val(shown("disp.type")), det("Persistence " + shown("disp.persist").toLowerCase())));
  swap($("deck"), cards);
}

/* Replace children, but keep keyboard focus on the same control, and never while a button is held down:
   a click needs its button to exist from press to release. */
let held = null;
document.addEventListener("pointerdown", e => { held = e.target; }, true);
for (const end of ["pointerup", "pointercancel"]) document.addEventListener(end, () => setTimeout(() => { held = null; }), true);
document.addEventListener("click", () => { held = null; }, true);
function swap(box, kids) {
  if (held && box.contains(held)) return;
  const key = box.contains(document.activeElement) && document.activeElement.dataset.key, top = box.scrollTop;
  box.replaceChildren(...kids.flat(Infinity).filter(Boolean));
  box.scrollTop = top;
  if (key) box.querySelector(`[data-key="${CSS.escape(key)}"]`)?.focus();
}

const probeById = id => S.hello.probes.find(p => p.id === id);
function probeOf(n) {
  const p = probeById(S.hello.prefs.channel_probes[n]);
  if (!p || !S.conn) return null;
  const want = p.unit === "A" ? "AMP" : "VOLT";
  const ratio = S.hello.ratios.reduce((a, b) => Math.abs(Math.log(b * p.volts_per_unit)) < Math.abs(Math.log(a * p.volts_per_unit)) ? b : a);
  return S.state[`ch${n}.unit`] === want && S.state[`ch${n}.ratio`] === ratio ? p : null;  // changed by hand since
}

const swatch = id => el("i.swatch", { style: "background:" + colour(id) });
document.addEventListener("focusin", e => { if (e.target.tagName === "INPUT") e.target.dataset.was = e.target.value; });
let panelKey = "";
function paintPanel(force) {
  const box = $("panel"), field = document.activeElement, typing = box.contains(field) && field.tagName === "INPUT" && field.value !== field.dataset.was;
  if (ANALYSIS[S.sel]) return paintAnalysis(box, force, typing);
  if (recorded() ? !S.rec : !S.conn) { panelKey = ""; box.replaceChildren(el("p.soft", {}, recorded() ? "The settings of the recording appear here." : "The settings of the scope appear here once it is connected.")); return; }
  if (recorded() && !(S.sel === "time" || S.rec.info.channels[S.sel])) S.sel = Object.keys(S.rec.info.channels)[0];
  const group = S.sel, n = group.startsWith("ch") ? Number(group[2]) : 0;
  const keys = recorded() ? (n ? [`${group}.scale`, `${group}.offset`] : ["time.scale", "time.offset"]) : S.hello.settings.filter(s => s.group === group && inUse(s)).map(s => s.key);
  const key = JSON.stringify([S.view, group, keys, keys.map(get), S.memory, S.hello.probes.length, S.hello.prefs.channel_probes]);
  if (!force && (key === panelKey || typing)) return;
  panelKey = key;
  const kids = [el("header", {}, n ? swatch(group) : null, el("h2", {}, recorded() && !n ? "Visible time" : GROUP[group]))];
  if (recorded()) {
    if (n) kids.push(el("p.soft", {}, S.rec.info.channels[group].label));
    const set = (label, value, change) => el("div.f", {}, el("label", {}, label), el("input", { value, "data-key": label, "aria-label": label, onchange: e => { const v = parseSI(e.target.value); if (v === null) return toast("Enter a time, for example 20m"); change(v); } }));
    kids.push(n ? keys.map(control) : [set("Visible time", si(S.rec.state["time.scale"] * 12, "s", 4), v => v > 0 && zoomRec(v / 12, S.rec.state["time.offset"])), set("Around", si(tidy(S.rec.state["time.offset"], S.rec.state["time.scale"]), "s", 6), v => zoomRec(S.rec.state["time.scale"], v))], n ? el("button", { "data-key": "fit", onclick: () => { autoScale(group); paint(true); } }, "Fit to the screen") : el("button", { "data-key": "all", onclick: showAll }, "Show the whole recording"));
    return swap(box, kids);
  }
  if (n) {
    const p = probeOf(n);
    kids.push(control(`ch${n}.on`), el("div.f", { "data-field": `ch${n}.probe` }, el("span.l", {}, "Probe"),
      el("select", { "data-key": "probe", "aria-label": "Probe", onchange: attempt(async e => {
        if (e.target.value === "+") { probeDialog({}); return paintPanel(true); }
        const r = await api("channel-probe", { channel: n, probe: e.target.value }); S.state = r.state; S.hello.prefs = r.prefs; paint(true);
      }) }, !p && el("option", { selected: true, disabled: true, value: "" }, "Set by hand"),
      S.hello.probes.map(q => el("option", { value: q.id, selected: p && p.id === q.id }, q.name)), el("option", { value: "+" }, "Add a probe…")),
      p && p.note && el("small", {}, p.note)));
  }
  for (const k of keys) if (!(n && k.endsWith(".on"))) kids.push(control(k));
  if (group === "disp") kids.push(el("button", { "data-key": "clear", onclick: () => act("clear") }, "Clear the scope's screen"));
  swap(box, kids);
}

function paintTop() {
  const lamp = $("lamp"), s = S.status, label = !S.conn ? "Not connected" : { STOP: "Stopped", WAIT: "Waiting for trigger", TD: "Triggered", RUN: "Running", AUTO: "Running, no trigger" }[s] || "Running";
  lamp.dataset.s = !S.conn ? "" : s === "STOP" ? "stop" : s === "WAIT" ? "wait" : "run";
  lamp.lastChild.textContent = label;
  $("link").textContent = S.conn ? (S.conn.demo ? "Simulated scope" : `${S.conn.model} at ${S.conn.host}`) : "Connect";
  const i = S.rec?.info;
  $("acqline").textContent = recorded() ? (i ? `${i.title}: ${points(i.points)}, ${si(i.dt, "s")} apart` : "") : S.conn ? `${si(S.state["acq.rate"], "Sa/s")}, ${shown("acq.memory")}` : "";
  $("acqline").title = $("acqline").textContent;
  $("cursors").setAttribute("aria-pressed", String(!!cursorTimes()));
  $("read").hidden = recorded(); $("read").disabled = !S.conn; $("shot").hidden = recorded(); $("shot").disabled = !S.conn;
  $("table").disabled = !Object.keys(frame().traces).length;
  $("demo").hidden = recorded() || !S.conn?.demo;
  if (S.demo && $("demo").value !== S.demo && document.activeElement !== $("demo")) $("demo").value = S.demo;
  for (const b of $("analysis").children) b.setAttribute("aria-pressed", String(b.dataset.a === S.sel || b.dataset.a === "spectrum" && !!S.work.spectrum.on));
}

function paint(force) {
  if (!S.hello) return;
  paintTop();
  if (S.view !== "tests") { paintDeck(); paintPanel(force); paintStrip(); drawScreen(); drawSpectrum(); }
}

/* ---- the screen -------------------------------------------------------- */

const canvas = $("screen");
let grab = null, dims = { w: 1, h: 1 };
const Yof = div => dims.h / 2 - div * dims.h / 8.6;
const divAt = y => (dims.h / 2 - y) / (dims.h / 8.6);
const Xof = t => dims.w / 2 + (t - now()["time.offset"]) / now()["time.scale"] * dims.w / 12;
const timeAt = x => now()["time.offset"] + (x - dims.w / 2) / (dims.w / 12) * now()["time.scale"];
const ink = id => css(id[0] === "c" ? "--c" + id[2] : "--" + id);
/* The vertical scale of any trace: a channel has the scope's, the others their own. */
function axis(id) {
  if (!(get(id + ".scale") > 0) || !isFinite(get(id + ".offset"))) autoScale(id);
  return { scale: get(id + ".scale") || 1, offset: get(id + ".offset") || 0 };
}
function autoScale(id) {
  const t = frame().traces[id]; if (!t?.lo.length) return;
  const lo = Math.min(...t.lo), hi = Math.max(...(t.hi || t.lo)), most = Math.max(Math.abs(lo), Math.abs(hi)), around = lo > 0.6 * hi && lo > 0 || hi < 0.6 * lo && hi < 0;
  const need = (around ? (hi - lo) / 5 : most / 3.6) || most / 3 || 1;
  let scale = nice(need, 1); if (nice(scale, -1) >= need) scale = nice(scale, -1);
  scale = Number(scale.toPrecision(6));
  const box = /^[mr]/.test(id) ? S.extra : now();
  box[id + ".scale"] = scale; box[id + ".offset"] = around ? -Number((Math.round((lo + hi) / 2 / scale) * scale).toPrecision(6)) : 0;
}
const valueAt = (t, time) => { const i = Math.round((time - t.t0) / t.dt), a = t.lo[i], b = t.hi?.[i]; return a === undefined ? NaN : b !== undefined && Math.abs(b) > Math.abs(a) ? b : a; };
const levelY = l => { const a = axis("ch" + l.n); return Yof((S.state[l.s.key] + a.offset) / a.scale); };
const clampY = y => Math.min(dims.h - 11, Math.max(11, y));

function flag(g, x, y, text, fill, left) {
  g.fillStyle = fill; g.beginPath();
  const d = left ? 1 : -1;
  g.moveTo(x, y - 10); g.lineTo(x + d * 18, y - 10); g.lineTo(x + d * 27, y); g.lineTo(x + d * 18, y + 10); g.lineTo(x, y + 10); g.fill();
  g.fillStyle = "#10272e"; g.textAlign = "center"; g.fillText(text, x + d * 11, y + 1);
}

function drawScreen() {
  const { g, w, h } = fit(canvas); dims = { w, h };
  g.strokeStyle = css("--grid"); g.lineWidth = 1;
  // The scope has a fixed grid. In a recording the lines are at round times instead.
  const free = recorded() && S.rec ? ticks(timeAt(0), timeAt(w), Math.max(4, w / 100)) : null;
  for (const x of free ? free.map(Xof) : Array.from({ length: 11 }, (_, i) => (i + 1) * w / 12)) { g.beginPath(); g.moveTo(x, 0); g.lineTo(x, h); g.globalAlpha = !free && Math.abs(x - w / 2) < 1 ? 1 : 0.55; g.stroke(); }
  for (let i = -4; i <= 4; i++) { g.beginPath(); g.moveTo(0, Yof(i)); g.lineTo(w, Yof(i)); g.globalAlpha = i ? 0.55 : 1; g.stroke(); }
  g.globalAlpha = 1;
  const st = now(), traces = frame().traces;
  if (!(recorded() ? S.rec : S.conn) || st["time.scale"] === undefined) return;
  const sel = traces[S.sel] ? S.sel : null, order = Object.keys(traces).filter(id => id !== sel && (id[0] !== "c" || st[id + ".on"]));
  if (sel) order.push(sel);
  for (const id of order) {
    const a = axis(id);
    drawEnvelope(g, traces[id], Xof, v => Yof((v + a.offset) / a.scale), ink(id), id === sel ? 1.9 : 1.4, id[0] === "r" ? [6, 4] : null);
  }
  drawLanes(g, w, h);
  g.fillStyle = css("--dim"); g.textAlign = "center";
  if (free) for (const t of free) { if (Xof(t) > 30 && Xof(t) < w - 30) g.fillText(si(t, "s", 6), Xof(t), h - 9); }
  else for (let i = 1; i < 12; i++) if (i % 2 === 0) g.fillText(si(Number((st["time.offset"] + (i - 6) * st["time.scale"]).toPrecision(6)), "s", 4), i * w / 12, h - 9);
  if (sel) { const a = axis(sel); g.textAlign = "left"; g.fillStyle = ink(sel); for (let i = -3; i <= 3; i++) g.fillText(si(Number((i * a.scale - a.offset).toPrecision(6)), traces[sel].unit), 34, Yof(i) - 8); }
  for (const id of order) { const a = axis(id); flag(g, 0, clampY(Yof(a.offset / a.scale)), id[0] === "c" ? id[2] : id.toUpperCase(), ink(id), true); }
  if (!recorded()) {
    const all = levels();
    for (const l of all) {
      if (!st[`ch${l.n}.on`]) continue;
      const y = clampY(levelY(l)), c = ink("ch" + l.n);
      if (grab?.kind === "level" && grab.key === l.s.key) { g.strokeStyle = c; g.setLineDash([6, 5]); g.beginPath(); g.moveTo(0, y); g.lineTo(w, y); g.stroke(); g.setLineDash([]); g.textAlign = "right"; g.fillStyle = c; g.fillText(shown(l.s.key), w - 36, y - 11); }
      flag(g, w, y, all.length > 1 && /^(High|Low)/.test(l.s.label) ? l.s.label[0] : "T", c, false);
    }
  }
  const tx = Math.min(w - 8, Math.max(8, Xof(0)));
  g.fillStyle = css("--glow"); g.beginPath(); g.moveTo(tx - 8, 0); g.lineTo(tx + 8, 0); g.lineTo(tx, 11); g.fill();
  const c = cursorTimes(); if (c) drawCursors(g, c, sel || order[0]);
}

/* Cursors stay at their place on the live screen, and at their moment in a recording. */
const cursorTimes = () => recorded() ? S.rec?.cursors || null : S.cursors && S.state["time.scale"] ? S.cursors.map(f => timeAt(f * dims.w)) : null;
function drawCursors(g, c, id) {
  const { w } = dims, t = frame().traces[id]; g.strokeStyle = g.fillStyle = css("--glow"); g.lineWidth = 1.2;
  c.forEach((time, i) => { const x = Xof(time); g.beginPath(); g.moveTo(x, 0); g.lineTo(x, dims.h); g.stroke(); g.textAlign = "left"; g.fillText("AB"[i], x + 5, 22); });
  const [a, b] = c.map(time => [time, t ? valueAt(t, time) : NaN]), dt = b[0] - a[0], u = t?.unit || "";
  const lines = [`A  ${si(a[0], "s", 5)}   ${si(a[1], u)}`, `B  ${si(b[0], "s", 5)}   ${si(b[1], u)}`, `B − A  ${si(dt, "s", 4)}   ${si(b[1] - a[1], u)}   ${dt ? si(1 / Math.abs(dt), "Hz", 4) : ""}`];
  const tw = Math.max(...lines.map(l => g.measureText(l).width)) + 24;
  g.fillStyle = css("--glow"); g.fillRect(w - tw - 38, 12, tw, 68); g.fillStyle = "#10272e"; g.textAlign = "left";
  lines.forEach((l, i) => g.fillText(l, w - tw - 26, 27 + i * 20));
}

const spot = e => { const b = canvas.getBoundingClientRect(); return [e.clientX - b.left, e.clientY - b.top]; };
function target(x, y) {
  const c = cursorTimes(), traces = frame().traces, ids = Object.keys(traces).filter(id => id[0] !== "c" || now()[id + ".on"]);
  if (c) { const i = c.findIndex(t => Math.abs(Xof(t) - x) < 9); if (i >= 0) return { kind: "cursor", i }; }
  if (x > dims.w - 34 && !recorded()) { const l = levels().find(l => S.state[`ch${l.n}.on`] && Math.abs(y - clampY(levelY(l))) < 14); if (l) return { kind: "level", key: l.s.key, n: l.n }; }
  if (x < 34) { const id = ids.find(id => { const a = axis(id); return Math.abs(y - clampY(Yof(a.offset / a.scale))) < 14; }); if (id) return { kind: "offset", id }; }
  let best = null, dist = 14;
  for (const id of ids) {
    const t = traces[id], i = Math.round((timeAt(x) - t.t0) / t.dt), a = axis(id); if (t.lo[i] === undefined) continue;
    const top = Yof(((t.hi ? t.hi[i] : t.lo[i]) + a.offset) / a.scale), low = Yof((t.lo[i] + a.offset) / a.scale), d = Math.max(top - y, y - low, 0);
    if (d < dist) { dist = d; best = id; }
  }
  return best ? { kind: "offset", id: best } : { kind: "time" };
}
canvas.onpointerdown = e => {
  if (recorded() ? !S.rec : !S.conn) return;
  const [x, y] = spot(e); grab = { ...target(x, y), x, y, moved: false };
  if (grab.kind === "offset") { grab.from = axis(grab.id).offset; if (!ANALYSIS[S.sel]) S.sel = grab.id; }
  if (grab.kind === "time") grab.from = now()["time.offset"];
  canvas.setPointerCapture(e.pointerId); S.pending++; paint();
};
canvas.onpointermove = e => {
  if (recorded() ? !S.rec : !S.conn) return;
  const [x, y] = spot(e);
  if (!grab) { canvas.style.cursor = { cursor: "ew-resize", level: "ns-resize", offset: "ns-resize", time: "grab" }[target(x, y).kind]; return; }
  if (Math.hypot(x - grab.x, y - grab.y) > 3) grab.moved = true;
  if (!grab.moved) return;
  const snap = (v, unit) => Number((Math.round(v / unit * 50) / 50 * unit).toPrecision(6));
  if (grab.kind === "cursor") { const at = Math.min(dims.w, Math.max(0, x)); if (recorded()) S.rec.cursors[grab.i] = timeAt(at); else S.cursors[grab.i] = at / dims.w; }
  if (grab.kind === "offset") { const a = axis(grab.id); (/^[mr]/.test(grab.id) ? S.extra : now())[grab.id + ".offset"] = snap(grab.from + (divAt(y) - divAt(grab.y)) * a.scale, a.scale); }
  if (grab.kind === "level") { const a = axis("ch" + grab.n); S.state[grab.key] = snap(divAt(y) * a.scale - a.offset, a.scale); }
  if (grab.kind === "time") {
    const to = grab.from - (x - grab.x) / (dims.w / 12) * now()["time.scale"];
    if (recorded()) return zoomRec(S.rec.state["time.scale"], to); S.state["time.offset"] = snap(to, S.state["time.scale"]);
  }
  drawScreen(); paintDeck();
};
canvas.onpointerup = canvas.onpointercancel = () => {
  if (!grab) return;
  const g = grab; grab = null; S.pending--;
  if (recorded()) { if (g.kind === "cursor") refreshRec(); return paint(true); }
  const key = { offset: `${g.id}.offset`, level: g.key, time: "time.offset" }[g.kind];
  if (g.moved && key) put(key, get(key)); else paint(true);
};
let wheelAt = 0;
canvas.addEventListener("wheel", e => {
  if (recorded() ? !S.rec : !S.conn) return; e.preventDefault();
  const dir = (e.deltaY || e.deltaX) > 0 ? 1 : -1, vertical = e.shiftKey && frame().traces[S.sel];
  if (recorded() && !vertical) {
    const t = timeAt(spot(e)[0]), k = Math.exp(Math.max(-60, Math.min(60, e.deltaY || e.deltaX)) / 250), s = S.rec.state;
    return zoomRec(s["time.scale"] * k, t + (s["time.offset"] - t) * k);
  }
  if (e.timeStamp - wheelAt < 110) return; wheelAt = e.timeStamp;
  step(vertical ? S.sel + ".scale" : "time.scale", dir);
}, { passive: false });
canvas.ondblclick = () => recorded() && S.rec && showAll();
new ResizeObserver(() => S.hello && S.view !== "tests" && drawScreen()).observe(canvas);

async function live() {
  for (;;) {
    if (!S.conn || S.view !== "scope" || document.hidden) { await sleep(150); continue; }
    try {
      const d = await api("live?" + frameQuery());
      if (S.view !== "scope") continue;
      takeLive(d); paint(); S.fails = 0;
    } catch (e) {
      if (e.gone || ++S.fails > 3) { S.conn = null; S.frame = null; paint(true); blank(e.message); }
      await sleep(600);
    }
    await sleep(25);
  }
}
function takeLive(d) {
  if (d.busy) return;
  S.status = d.status; S.demo = d.demo; S.missing = d.missing;
  if (S.pending) return;
  S.state = d.state; S.memory = d.memory_options;
  if (d.frame) S.frame = d.frame;
}
const sleep = ms => new Promise(r => setTimeout(r, ms));

function blank(problem) {
  if (recorded()) return blankRec();
  $("blank").replaceChildren(...(S.conn ? [] : [el("h2", {}, problem ? "The connection was lost" : "Connect your scope"),
    el("p", {}, problem || "Use a network cable between the scope and your network. You can also look around first with a simulated scope."),
    el("div", {}, S.hello.prefs.host && el("button.go", { onclick: () => connect({ host: S.hello.prefs.host }) }, "Connect to " + S.hello.prefs.host),
      el("button" + (S.hello.prefs.host ? "" : ".go"), { onclick: connectDialog }, S.hello.prefs.host ? "Another address" : "Connect"), el("button", { onclick: () => connect({ demo: true }) }, "Try the simulated scope"))]));
}

/* ---- connecting -------------------------------------------------------- */

const connect = attempt(async body => {
  toast(body.demo ? "Starting the simulated scope" : "Connecting");
  S.conn = null;
  const c = await api("connect", body);
  S.conn = c; S.fails = 0; S.frame = null; $("toast").classList.remove("on");
  if (!body.demo) S.hello.prefs.host = c.host;
  $("dlg").close(); blank();
  takeLive(await api("live?" + frameQuery()));
  paint(true); if (S.view === "tests") paintTests();
});

function dialog(title, body, wide) {
  const d = $("dlg"); d.className = wide ? "wide" : "";
  d.replaceChildren(el("div.body", {}, el("h2", {}, title), body));
  if (!d.open) d.showModal();
}
const closer = (text = "Cancel") => el("button", { type: "button", onclick: () => $("dlg").close() }, text);

function connectDialog() {
  const host = el("input", { value: S.hello.prefs.host || "", placeholder: "192.168.1.23", "aria-label": "IP address of the scope" }), list = el("div.f", {});
  dialog("Connect a scope", el("form", { onsubmit: e => { e.preventDefault(); connect({ host: host.value }); } },
    el("div.f", {}, el("label", {}, "IP address of the scope"), el("div.row", {}, host, el("button.go", {}, "Connect")),
      el("small", {}, "On a DS1054Z you find it under Utility, IO Setting, LAN Conf.")),
    el("div.f", {}, el("button", { type: "button", onclick: async e => {
      e.target.disabled = true; list.replaceChildren(el("p.soft", {}, "Looking through your network. This takes a few seconds."));
      try {
        const { scopes } = await api("find", {});
        list.replaceChildren(...(scopes.length ? scopes.map(s => el("button.item", { type: "button", disabled: !s.supported, onclick: () => connect({ host: s.host }) }, el("b", {}, s.host), el("small", {}, s.idn + (s.supported ? "" : " (not supported yet)"))))
          : [el("p.soft", {}, "No scope answered. Check the network cable and enter the address by hand.")]));
      } catch (x) { list.replaceChildren(el("p", {}, x.message)); }
      e.target.disabled = false;
    } }, "Find scopes on my network"), list),
    el("div.acts", {}, el("button", { type: "button", onclick: () => connect({ demo: true }) }, "Use the simulated scope"), el("span.grow"),
      S.conn && el("button", { type: "button", onclick: attempt(async () => { await api("disconnect", {}); S.conn = null; S.status = ""; S.frame = null; $("dlg").close(); blank(); paint(true); if (S.view === "tests") paintTests(); }) }, "Disconnect"), closer("Close"))));
  host.focus();
}

/* ---- find anything ----------------------------------------------------- */

function commands() {
  const out = [];
  const modes = spec("trig.mode").options, view = id => { if (S.view === "tests") show("scope"); choose(id); };
  for (const s of S.hello.settings) out.push({ boost: s.when["trig.mode"] && inUse(s) ? 0.6 : 0, text: `${GROUP[s.group]}${s.when["trig.mode"] ? ", " + modes.find(o => o.value === s.when["trig.mode"][0]).label.toLowerCase() : ""}: ${s.label}`, words: `${s.words} ${s.group} ${(s.options || []).map(o => o.label).join(" ")}`, right: !S.conn ? "" : inUse(s) ? shownLive(s.key) : "", go: () => reveal(s.group, s.key) });
  for (const m of S.hello.meters) out.push({ text: `Measure: ${m.label}`, words: `${m.words} ${m.group} measurement`, right: "Measure", go: () => { view("measure"); const src = m.signals === 2 ? [S.source, S.source2] : [S.source]; if (src.some(x => !x)) return toast("This needs more visible signals.");
    if (!S.work.measures.some(x => x.name === m.name && x.sources.join() === src.join())) setWork({ measures: [...S.work.measures, { name: m.name, sources: src }] }); } });
  out.push({ text: "Spectrum (FFT)", words: "frequency fourier harmonics noise hum analyser", right: "Analysis", go: () => { view("spectrum"); setWork({ spectrum: { ...S.work.spectrum, on: true } }); } },
    { text: "Maths channels", words: "formula calculate power difference filter", right: "Analysis", go: () => view("maths") }, { text: "References", words: "compare keep trace memory golden", right: "Analysis", go: () => view("maths") },
    { text: "Read the scope's memory", words: "deep record zoom recording samples download", right: "Recording", go: () => readMemory(false) }, { text: "Record once and look at it", words: "single shot deep memory", right: "Recording", go: () => readMemory(true) },
    { text: "Open a saved recording", words: "file load npz", right: "Recording", go: openFile }, { text: "Save the visible signals as a table", words: "csv export excel", right: "Recording", go: saveTable });
  for (const [k, d] of Object.entries(S.hello.decoders)) out.push({ text: `Decode ${d.name}`, words: `${d.words} decoder protocol bus bytes`, right: "Analysis", go: () => { view("decode"); $("panel").querySelector(`[data-key="add${k}"]`)?.click(); } });
  for (const n of CH) out.push({ text: `Channel ${n}: Probe`, words: `probe clamp current ch${n}`, right: probeOf(n)?.name || "", go: () => reveal(`ch${n}`, `ch${n}.probe`) });
  for (const [k, t, w] of [["run", "Run", "start"], ["stop", "Stop", "freeze hold"], ["single", "Single recording", "one shot once"], ["force", "Force trigger", "now"], ["auto", "Auto set", "automatic autoscale setup"], ["clear", "Clear the scope's screen", "erase"]])
    out.push({ text: t, words: w, right: "Action", go: () => act(k) });
  out.push({ text: "Cursors", words: "measure delta time difference", right: "Screen", go: toggleCursors }, { text: "Save the scope's screen as an image", words: "screenshot png export", right: "Screen", go: shot },
    { text: "Connect a scope", words: "network ip lan find", right: "", go: connectDialog }, { text: "Add a probe", words: "current clamp new custom", right: "", go: () => probeDialog({}) }, { text: "Manage probes", words: "calibration clamp edit", right: "", go: probesDialog });
  for (const t of S.hello.sequences) out.push({ text: `Test: ${t.name}`, words: t.about + " sequence", right: "Test", go: () => { S.test = t.id; S.result = null; show("tests"); } });
  return out;
}
const shownLive = key => { const v = S.view; S.view = "scope"; try { return shown(key); } finally { S.view = v; } };
let hits = [], hit = 0;
function search() {
  const words = $("q").value.toLowerCase().split(/\s+/).filter(Boolean);
  hits = commands().map(c => { const name = c.text.toLowerCase(), all = name + " " + c.words.toLowerCase();
    return { c, score: words.every(w => all.includes(w)) ? words.reduce((s, w) => s + (name.includes(w) ? 2 : 1), 0) + (S.sel && c.text.startsWith(GROUP[S.sel]) ? 0.5 : 0) + (c.boost || 0) : -1 }; })
    .filter(h => h.score >= 0).sort((a, b) => b.score - a.score).slice(0, 40).map(h => h.c);
  hit = 0; listHits();
}
function listHits() {
  $("hits").replaceChildren(...(hits.length ? hits.map((c, i) => el("li", { role: "option", "aria-selected": String(i === hit), onclick: () => pick(i) }, el("span", {}, c.text), el("span", {}, c.right))) : [el("li", {}, "Nothing found. Try another word, such as noise or voltage.")]));
  $("hits").children[hit]?.scrollIntoView({ block: "nearest" });
}
function pick(i) { const c = hits[i]; $("palette").close(); c?.go(); }
function openFind() { if (document.querySelector("dialog[open]")) return; $("q").value = ""; $("palette").showModal(); search(); }
$("q").oninput = search;
$("q").onkeydown = e => {
  if (e.key === "Escape") { e.preventDefault(); return $("palette").close(); }  // a search field would only clear itself
  if (e.key === "ArrowDown") hit = Math.min(hits.length - 1, hit + 1); else if (e.key === "ArrowUp") hit = Math.max(0, hit - 1);
  else if (e.key === "Enter") { e.preventDefault(); return pick(hit); } else return;
  e.preventDefault(); listHits();
};
async function reveal(group, key) {
  show("scope"); S.sel = group;
  // The search also finds settings of another trigger type: choose that type first.
  if (S.conn) for (const [k, v] of Object.entries(spec(key)?.when || {})) if (!v.includes(S.state[k])) await putScope(k, v[0]);
  paint(true);
  const f = document.querySelector(`[data-field="${key}"]`); if (!f) return;
  f.classList.add("f", "hit"); f.scrollIntoView({ block: "center" }); (f.querySelector("[aria-pressed=true]") || f.querySelector("input,select,button"))?.focus();
  setTimeout(() => f.classList.remove("hit"), 1700);
}
const save = attempt(async path => {
  const res = await fetch("/api/" + path);
  if (!res.ok) throw new Error((await res.json()).error);
  const name = /filename="(.+)"/.exec(res.headers.get("Content-Disposition"))[1], url = URL.createObjectURL(await res.blob());
  el("a", { href: url, download: name }).click(); setTimeout(() => URL.revokeObjectURL(url), 5000); toast("Saved as " + name);
});
const shot = () => save("screenshot");
const saveTable = () => { const s = now(), q = recorded() ? `recorded=1&from=${s["time.offset"] - 6 * s["time.scale"]}&to=${s["time.offset"] + 6 * s["time.scale"]}` : ""; save("table?" + q); };

/* ---- probes ------------------------------------------------------------ */

const probesChanged = r => { S.hello.probes = r.probes; paint(true); if (S.view === "tests") paintTests(); };
function probesDialog() {
  const line = p => el("tr", {}, el("td", {}, p.name, el("br"), el("small.soft", {}, `${si(p.volts_per_unit, "V")} per ${p.unit}, ±${+(p.gain_error * 100).toFixed(2)} % ±${si(p.offset_error, p.unit)}` + (p.ac_error && !p.calibration?.ac ? `, ±${si(p.ac_error, p.unit)} extra for AC` : "") + (p.calibration ? `, corrected ×${p.calibration.gain.toFixed(4)} on ${p.calibration.date}` : ""))),
    el("td.n", {}, p.calibration && el("button.quiet", { onclick: attempt(async () => { probesChanged(await api("probes/uncalibrate", { id: p.id })); probesDialog(); }) }, "Remove correction"),
      el("button.quiet", { onclick: () => probeDialog(p) }, p.origin === "own" ? "Edit" : "Copy and edit"),
      p.origin === "own" && el("button.quiet", { onclick: attempt(async () => { probesChanged(await api("probes/delete", { id: p.id })); probesDialog(); }) }, "Delete")));
  dialog("Probes", el("div.body", {}, el("table", {}, S.hello.probes.map(line)), el("div.acts", {}, el("button.go", { onclick: () => probeDialog({}) }, "Add a probe"), el("span.grow"), closer("Close"))), true);
}
function probeDialog(p) {
  const own = p.origin === "own", f = {};
  const field = (k, label, value, hint, attrs) => el("div.f", {}, el("label", {}, label), f[k] = el("input", { value: value ?? "", "aria-label": label, ...attrs }), hint && el("small", {}, hint));
  f.quantity = el("select", { "aria-label": "Measures" }, ["current", "voltage"].map(q => el("option", { value: q, selected: (p.quantity || "current") === q }, q === "current" ? "Current" : "Voltage")));
  f.dc = el("input", { type: "checkbox", checked: p.dc !== false, style: "width:20px;min-height:20px" });
  const num = (v, unit = "") => v || v === 0 ? si(v, unit, 5) : "";
  dialog(own ? "Edit probe" : "Add a probe", el("form", { onsubmit: attempt(async e => {
    e.preventDefault();
    const n = k => f[k].value.trim() ? parseSI(f[k].value) : null;
    probesChanged(await api("probes/save", { ...(own ? { id: p.id } : {}), name: f.name.value, quantity: f.quantity.value, volts_per_unit: n("volts"), gain_error: (n("gain") || 0) / 100, offset_error: n("offset") || 0, ac_error: p.ac_error || 0, bandwidth: n("band"), max: n("max"), dc: f.dc.checked, note: f.note.value, checked: "entered by hand" }));
    $("dlg").close();
  }) },
    field("name", "Name", own ? p.name : p.name ? p.name + " (own)" : "", null, { required: true, placeholder: "My clamp, 10 A range" }),
    el("div.two", {}, el("div.f", {}, el("label", {}, "Measures"), f.quantity), field("volts", "Output per ampere or volt", num(p.volts_per_unit, "V"), "100 mV/A is 100m", { required: true })),
    el("div.two", {}, field("gain", "Error of the reading, in %", p.gain_error ? +(p.gain_error * 100).toFixed(4) : ""), field("offset", "Constant error, in A or V", num(p.offset_error), "±5 mA is 5m")),
    el("div.two", {}, field("max", "Largest value, in A or V", num(p.max)), field("band", "Bandwidth, in Hz", num(p.bandwidth), "20 kHz is 20k")),
    el("label", { style: "display:flex;gap:9px;align-items:center" }, f.dc, "Also measures direct current"),
    field("note", "Reminder", p.note || "", "Shown when you choose this probe."),
    el("div.acts", {}, el("button.go", {}, "Save probe"), closer())));
}

/* ---- tests ------------------------------------------------------------- */

const WORD = { pass: "Passed", info: "Measured", warn: "Attention", fail: "Failed" };
const currentTest = () => S.hello.sequences.find(t => t.id === S.test) || S.hello.sequences.find(t => t.id === "probe-compensation") || S.hello.sequences[0];
function formOf(t) {
  if (!S.forms[t.id]) S.forms[t.id] = { params: Object.fromEntries(Object.entries(t.params).map(([k, p]) => [k, p.default])),
    wiring: Object.fromEntries(Object.entries(t.inputs).map(([k, i]) => {
      const mine = CH.map(n => [n, probeOf(n)]).find(([, p]) => p && p.quantity === i.quantity && (p.dc || !i.needs_dc));
      return [k, mine && Object.keys(t.inputs).length === 1 ? { channel: mine[0], probe: mine[1].id } : { channel: i.channel, probe: i.probe }];
    })) };
  return S.forms[t.id];
}
const active = () => !!(S.run && S.run.active);

function paintTests() { paintList(); paintSide(); paintMain(); }

/* The usual order, with groups of other people's tests at the end. */
function TEST_GROUPS() {
  const order = ["Scope and probes", "Mains and leakage", "Power supplies", "Switches and digital signals"], found = [...new Set(S.hello.sequences.filter(t => t.origin !== "own").map(t => t.group || "Other tests"))];
  return [...order.filter(g => found.includes(g)), ...found.filter(g => !order.includes(g))];
}
function paintList() {
  const own = S.hello.sequences.filter(t => t.origin === "own"), item = t =>
    el("button.item", { "aria-current": String(!S.result && t.id === currentTest().id), disabled: active(), "data-key": "t" + t.id, onclick: () => { S.test = t.id; S.result = null; paintTests(); } }, t.name);
  swap($("testlist"), [
    S.hello.runs.length ? [el("h3", {}, "Results"), [...S.hello.runs].reverse().map(r => el("button.item", { "aria-current": String(S.result?.run === r.run), disabled: active(), "data-key": "r" + r.run, onclick: attempt(() => openResult(r.run)) },
      r.name, el("small", {}, `${WORD[r.overall]}, ${new Date(r.started * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}. ${r.headline}`)))] : null,
    TEST_GROUPS().map(g => [el("h3", {}, g), S.hello.sequences.filter(t => t.origin !== "own" && (t.group || "Other tests") === g).map(item)]),
    own.length ? [el("h3", {}, "Your tests"), own.map(item)] : null,
    S.hello.broken.map(b => el("button.item", { onclick: () => editor(b.text, b.file) }, b.file, el("small", {}, "Contains a mistake"))),
    el("button.quiet", { style: "text-align:left", disabled: active(), onclick: openFile }, "Open a saved recording")]);
}

function paintSide() {
  const t = S.result ? S.result.sequence_view : currentTest(), res = S.result, box = $("testside"), form = res ? { params: res.params, wiring: res.wiring } : formOf(t);
  const again = res && t.analysis_params;
  const change = (k, v) => { if (res) { S.result.params = { ...S.result.params, [k]: v }; recalc(); } else form.params[k] = v; };
  const kids = [el("header", {}, el("h2", {}, res ? "Settings of this result" : "Set up"))];
  for (const [k, i] of Object.entries(t.inputs)) {
    const w = form.wiring[k], probes = S.hello.probes.filter(p => p.quantity === i.quantity), p = probeById(w.probe);
    kids.push(el("div.f", {}, el("span.l", {}, i.label), el("div.seg", { role: "group", "aria-label": i.label + ", channel" }, CH.map(n => el("button", { "aria-pressed": String(w.channel === n), disabled: active() || !!res, "data-key": k + n, onclick: () => { w.channel = n; paintSide(); } }, "CH" + n))),
      el("select", { disabled: active() || !!res, "aria-label": i.label + ", probe", "data-key": k + "p", onchange: e => { if (e.target.value === "+") probeDialog({ quantity: i.quantity }); else w.probe = e.target.value; paintSide(); } },
        !p && el("option", { selected: true }, w.probe), probes.map(q => el("option", { value: q.id, selected: q.id === w.probe }, q.name)), el("option", { value: "+" }, "Add a probe…")),
      p?.note && el("small", {}, p.note), i.needs_dc && p && !p.dc && el("small", { style: "color:var(--fail)" }, "This probe cannot see direct current.")));
  }
  for (const [k, p] of Object.entries(t.params)) {
    const off = active() || (res && !again.includes(k)), v = form.params[k];
    const label = o => typeof o === "number" ? si(o, p.unit || "") : o[0].toUpperCase() + o.slice(1);
    kids.push(el("div.f", {}, el("span.l", {}, p.label), p.choices
      ? el("div.seg", { role: "group", "aria-label": p.label }, p.choices.map(o => el("button", { "aria-pressed": String(o === v), disabled: off, "data-key": k + o, onclick: () => { change(k, o); if (!res) paintSide(); } }, label(o))))
      : el("input", { value: si(v, p.unit || "", 5), disabled: off, "aria-label": p.label, "data-key": k, onchange: e => { const n = parseSI(e.target.value); if (n === null) toast("Enter a number, for example 20m or 1.5"); else change(k, n); e.target.value = si(n ?? v, p.unit || "", 5); } }),
      p.hint && el("small", {}, p.hint)));
  }
  kids.push(el("div.stick", {}, res
    ? el("button.go", { onclick: () => { if (!S.hello.sequences.some(q => q.id === t.id)) return toast("This test is not in your list. Save it under your tests first."); S.test = t.id; S.forms[t.id] = { params: { ...res.params }, wiring: structuredClone(res.wiring) }; S.result = null; start(); } }, "Record again")
    : el("button.go", { disabled: active(), onclick: start }, "Start test"),
    el("div.acts", {}, el("button.quiet", { onclick: () => editor(t.text, t.name) }, "Edit a copy"), !res && t.origin === "own" && el("button.quiet", { onclick: attempt(async () => { S.hello = (await api("sequences/delete", { id: t.id })).hello; S.test = null; paintTests(); }) }, "Delete"), el("button.quiet", { onclick: probesDialog }, "Probes"))));
  swap(box, kids);
}

const start = attempt(async () => {
  if (!S.conn) { connectDialog(); return; }
  const t = currentTest(), f = formOf(t);
  S.result = null; S.run = await api("run/start", { id: t.id, params: f.params, wiring: f.wiring });
  paintTests(); follow();
});
async function follow() {
  let last = "";
  while (active()) {
    await sleep(120);
    try { S.run = await api("run"); } catch (e) { toast(e.message); S.run = null; break; }
    const now = JSON.stringify([S.run.phase, S.run.step, Math.round(S.run.progress * 40)]);
    if (now !== last) { last = now; S.status = { armed: "WAIT", recording: "RUN" }[S.run.phase] || "STOP"; paintTop(); paintMain(); }
  }
  const r = S.run; S.run = r?.phase === "failed" ? r : null;
  if (r?.run) { S.hello.runs = S.hello.runs.filter(x => x.run !== r.run); const d = await api("run/details?run=" + r.run); S.hello.runs.push(d); S.result = d; S.zoom = null; }
  paintTests();
}
const openResult = async id => { S.result = await api("run/details?run=" + id); S.run = null; S.zoom = null; paintTests(); };
const recalc = attempt(async () => {
  try { S.result = await api("run/again", { run: S.result.run, params: S.result.params }); S.hello.runs = S.hello.runs.map(r => r.run === S.result.run ? S.result : r); }
  catch (e) { S.result = await api("run/details?run=" + S.result.run); paintTests(); throw e; }
  paintTests();
});
function openFile() {
  el("input", { type: "file", accept: ".npz", onchange: attempt(async e => {
    const d = await api("run/open", e.target.files[0]); if (d.info) { S.reader = null; show("rec"); return openRec(d.info); }
    show("tests"); S.hello.runs.push(d); S.result = d; S.zoom = null; paintTests();
  }) }).click();
}

function paintMain() {
  const box = $("testmain");
  if (active()) return box.replaceChildren(guide());
  if (S.result) return paintResult(box);
  const t = currentTest();
  box.replaceChildren(el("h1", {}, t.name), el("p", {}, t.about),
    ...(S.run?.phase === "failed" ? [el("div.note.fail", {}, el("b", {}, "The test stopped. "), S.run.error)] : []),
    ...(t.safety.length ? [el("div.note.warn", {}, el("h3", {}, "Before you start"), el("ul", {}, t.safety.map(s => el("li", {}, s))))] : []),
    el("h3", {}, "What you will do"), el("ol", {}, t.steps.flatMap(s => [s.do, s.armed].filter(Boolean)).map(s => el("li", {}, s))),
    !S.conn ? el("div.acts", {}, el("button.go", { onclick: connectDialog }, "Connect a scope"), el("button", { onclick: () => connect({ demo: true }) }, "Try with the simulated scope")) : "");
}
function guide() {
  const r = S.run, count = r.steps > 1 ? el("span.soft", {}, `Step ${r.step + 1} of ${r.steps}`) : null, cancel = el("button.alt", { onclick: attempt(() => api("run/cancel", {})) }, "Cancel");
  const send = p => attempt(() => api(p, {}));
  if (r.phase === "prompt") return el("div.guide", {}, count, el("p.say", {}, r.do), el("div.acts", {}, el("button.go", { autofocus: true, onclick: send("run/proceed") }, "Ready"), cancel));
  if (r.phase === "armed") return el("div.guide.armed", {}, count, el("p.say", {}, r.armed), el("p.soft", {}, "The scope is waiting. The recording starts by itself when the current or voltage passes the start level."), el("div.acts", {}, el("button.alt", { onclick: send("run/force") }, "Record now anyway"), cancel));
  const text = { setup: "Setting up the scope", recording: "Recording", reading: "Reading the recording from the scope", working: "Working out the results" }[r.phase] || "Working";
  return el("div.guide", {}, count, el("p.say", {}, text), r.phase === "reading" && el("progress", { value: r.progress }), el("div.acts", {}, cancel));
}

function paintResult(box) {
  const r = S.result, link = p => `${p}?run=${r.run}`;
  S.zoom ||= { a: r.from, b: r.to };
  const graphs = [], zoomTo = (a, b) => { S.zoom.a = a ?? r.from; S.zoom.b = b ?? r.to; reset.hidden = a === null; graphs.forEach(g => attempt(() => g.refresh())()); };
  const reset = el("button.quiet", { hidden: S.zoom.a === r.from && S.zoom.b === r.to, onclick: () => zoomTo(null, null) }, "Show everything");
  const figs = r.plots.map((p, i) => {
    const glass = el("div.glass");
    graphs.push(new Graph(glass, p, (n, a, b) => api(`run/plot?run=${r.run}&signal=${encodeURIComponent(n)}&from=${a}&to=${b}`), S.zoom, zoomTo));
    return el("figure.fig", { style: "margin:0" }, el("div.head", {}, el("h3", {}, p.title), p.show.length > 1 ? p.names.map((n, j) => el("span.key", {}, el("i", { style: `background:var(--c${j + 1})` }), n)) : null, el("span.grow"), i ? null : reset, el("button.quiet", { onclick: () => save(link("run/csv") + "&plot=" + i) }, "Save as table")), glass);
  });
  box.replaceChildren(el("h1", {}, r.name),
    ...(r.verdict.length ? r.verdict : [{ status: "info", text: "Measured." }]).map(v => el(`div.note.big.${v.status}`, {}, v.text)),
    ...(r.warnings.length ? [el("div.note.warn", {}, el("h3", {}, "Check these first"), el("ul", {}, r.warnings.map(w => el("li", {}, w))))] : []),
    ...(r.save && S.conn && r.overall !== "fail" ? [el("div.acts", {}, el("button.go", { onclick: attempt(async () => { S.hello.probes = (await api("run/save-gain", { run: r.run })).probes; toast("Correction saved with the probe"); paintSide(); }) }, "Save the correction with this probe"))] : []),
    ...r.decoded.filter(d => d.lanes.length).map(d => el("figure.fig", { style: "margin:0" }, el("h3", {}, d.label), d.lanes.map(l => [el("p.soft", { style: "margin:4px 0" }, `${l.name}, ${l.total} in total`),
      el("div.bytes", {}, l.events.map(e => el("span.byte." + e.kind, { title: si(e.a, "s", 6) }, e.text)))]))),
    ...figs, el("p.soft", {}, "Drag across a graph to zoom in. Double-click to see everything again."),
    el("table", {}, el("tr", {}, el("th", {}, "Result"), el("th.n", {}, "Value"), el("th.n", {}, "Uncertainty")), r.results.map(m => el("tr", {}, el("td", {}, m.label, m.error && el("small.soft", {}, " " + m.error)), el("td.n", {}, el("b", {}, m.text)), el("td.n.soft", {}, m.spread_text ? "± " + m.spread_text : "")))),
    el("p.soft", {}, "The uncertainty adds the data sheet errors of the probe and the scope."),
    el("div.acts", {}, el("button", { onclick: () => save(link("run/report")) }, "Save report"), el("button", { onclick: () => save(link("run/recording")) }, "Save recording"),
      r.sequence_view.steps.map((t, i, all) => el("button", { onclick: attempt(async () => { const v = await api("recording/run", { run: r.run, step: t.id }); S.reader = null; show("rec"); openRec(v.info); }) }, all.length > 1 ? `Raw signal of step ${i + 1}` : "Look at the raw signal"))));
  graphs.forEach(g => attempt(() => g.refresh())());
}

function editor(text, name) {
  const own = S.hello.sequences.find(t => t.text === text)?.origin === "own";
  if (!own) text = text.replace(/^id: *(\S+)/m, "id: my-$1").replace(/^name: *(.+)/m, "name: $1 (mine)");
  const area = el("textarea", { value: text, spellcheck: false, "aria-label": "Test sequence" }), says = el("p.soft", {}, "Saved tests live in " + S.hello.folder);
  const check = then => async () => { try { await then(); } catch (e) { says.className = "note fail"; says.textContent = e.message; } };
  dialog(own ? "Edit " + name : "Make your own version of " + name, el("div.body", {}, area, says, el("div.acts", {},
    el("button.go", { onclick: check(async () => { const r = await api("sequences/save", { text: area.value }); S.hello = r.hello; delete S.forms[r.id]; S.test = r.id; S.result = null; $("dlg").close(); show("tests"); }) }, "Save test"),
    el("button", { onclick: check(async () => { await api("sequences/check", { text: area.value }); says.className = "note pass"; says.textContent = "No mistakes found."; }) }, "Check"), closer())), true);
}

/* ---- start ------------------------------------------------------------- */

function show(view) {
  if (active() && view !== "tests") return toast("A test is running. Cancel it to go back to the scope.");
  S.view = view;
  for (const b of document.querySelectorAll("nav button")) b.setAttribute("aria-pressed", String(b.dataset.view === view));
  $("scope").hidden = view === "tests"; $("tests").hidden = view !== "tests";
  if (view === "tests") return paintTests();
  if (view === "scope" && !GROUP[S.sel] && !ANALYSIS[S.sel]) S.sel = "ch1";
  blank(); paint(true); if (view === "rec" && S.rec) refreshRec();
}
document.querySelectorAll("nav button").forEach(b => b.onclick = () => show(b.dataset.view));
$("find").onclick = openFind; $("link").onclick = connectDialog; $("shot").onclick = shot; $("cursors").onclick = () => toggleCursors(); $("read").onclick = () => readMemory(false); $("table").onclick = saveTable;
$("analysis").append(...Object.entries(ANALYSIS).map(([k, label]) => el("button", { "data-a": k, onclick: () => choose(k) }, label)));
$("demo").onchange = attempt(async e => { const r = await api("demo", { name: e.target.value }); S.state = r.state; S.demo = e.target.value; paint(true); });
$("lamp").onclick = () => !S.conn ? connectDialog() : active() ? toast("A test is running.") : act(running() ? "stop" : "run");
$("help").onclick = () => dialog("Shortcuts", el("div.body", {}, el("table", {}, [["Ctrl K or /", "Find any setting, action or test"], ["Space", "Run or stop"], ["S", "Single recording"], ["1 to 4", "Select a channel; press again to show or hide it"], ["T", "Trigger settings"], ["C", "Cursors"], ["Scroll", "Change time per division"], ["Shift and scroll", "Change the scale of the selected channel"], ["Drag a trace", "Move it up or down"], ["Drag T at the right edge", "Trigger level"], ["Drag the background", "Move through time"], ["M, F, X, D", "Measure, spectrum, maths, decode"], ["R", "Read the scope's memory"], ["Arrow keys, 0", "In a recording: move, or show everything"]].map(([a, b]) => el("tr", {}, el("td", {}, el("b", {}, a)), el("td", {}, b)))), el("p.soft", {}, `ScopeDeck ${S.hello.version}. Free software under the GNU General Public License, version 3 or later, without any warranty. `, el("a", { href: "https://github.com/Kwabratseur/scopedeck", target: "_blank", rel: "noopener" }, "Source code")), el("div.acts", {}, closer("Close"))));
$("palette").onclick = e => { if (e.target === $("palette")) $("palette").close(); };
document.addEventListener("keydown", e => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); return openFind(); }
  if (e.ctrlKey || e.metaKey || e.altKey || document.querySelector("dialog[open]") || /INPUT|SELECT|TEXTAREA/.test(document.activeElement.tagName)) return;
  if (e.key === "/") { e.preventDefault(); return openFind(); }
  if (S.view === "tests") return;
  const panel = { m: "measure", f: "spectrum", x: "maths", d: "decode" }[e.key];
  if (panel) return choose(panel);
  if (e.key === "c") return toggleCursors();
  if (e.key === "r") return readMemory(false);
  if (S.view === "rec") {
    const s = S.rec?.state; if (!s) return;
    if (e.key === "0") showAll(); else if (/^Arrow(Left|Right)$/.test(e.key)) zoomRec(s["time.scale"], s["time.offset"] + (e.key === "ArrowLeft" ? -2 : 2) * s["time.scale"]);
    else if (S.rec.info.channels["ch" + e.key]) choose("ch" + e.key);
    return;
  }
  if (!S.conn) return;
  if (e.key === " " && document.activeElement.tagName !== "BUTTON") { e.preventDefault(); act(running() ? "stop" : "run"); }
  else if (e.key === "s") act("single");
  else if (e.key === "t") { S.sel = "trig"; paint(true); }
  else if (/^[1-4]$/.test(e.key)) { const g = "ch" + e.key; if (S.sel === g) put(g + ".on", !S.state[g + ".on"]); else { S.sel = g; paint(true); } }
});

(async () => {
  try { S.hello = await api("hello"); } catch (e) { return toast(e.message); }
  S.conn = S.hello.connection; S.work = S.hello.work;
  $("demo").append(...S.hello.demos.map(d => el("option", { value: d.value }, d.label)));
  if (S.conn) takeLive(await api("live"));
  await document.fonts.ready;
  blank(); paint(true); live();
  new EventSource("/api/events");
  if (S.hello.recording.info) { S.view = "rec"; openRec(S.hello.recording.info); S.view = "scope"; paint(true); }
})();
