/* SPDX-License-Identifier: GPL-3.0-or-later */
"use strict";
const $ = id => document.getElementById(id);
const S = { hello: null, conn: null, state: {}, traces: {}, status: "", memory: [], view: "scope", sel: "ch1", pending: 0,
  cursors: null, test: null, forms: {}, run: null, result: null, graphs: [] };
const CH = [1, 2, 3, 4];
const colour = n => `var(--c${n})`;

/* el("div.note.pass", {onclick}, "text", node, ...) */
function el(tag, props, ...kids) {
  const [name, ...classes] = tag.split(".");
  const node = document.createElement(name);
  if (classes.length) node.className = classes.join(" ");
  for (const [k, v] of Object.entries(props || {})) {
    if (v === null || v === undefined) continue;
    if (k.startsWith("on")) node[k] = v;
    else if (k === "style") node.style.cssText = v;
    else if (k in node && !k.startsWith("aria") && k !== "list") node[k] = v;
    else node.setAttribute(k, v);
  }
  node.append(...kids.flat(Infinity).filter(k => k !== null && k !== undefined && k !== false));
  return node;
}

let toastTimer;
function toast(text) {
  const box = $("toast"), open = document.querySelector("dialog[open]");
  (open || document.body).append(box);
  box.textContent = text; box.classList.add("on");
  clearTimeout(toastTimer); toastTimer = setTimeout(() => box.classList.remove("on"), 6000);
}

async function api(path, body) {
  let res;
  try {
    res = await fetch("/api/" + path, body === undefined ? {} :
      { method: "POST", headers: { "X-ScopeDeck": "1" }, body: body instanceof Blob ? body : JSON.stringify(body) });
  } catch { throw Object.assign(new Error("ScopeDeck itself has stopped. Start it again."), { gone: true }); }
  const data = await res.json().catch(() => ({ error: "Unexpected answer from ScopeDeck." }));
  if (!res.ok) throw Object.assign(new Error(data.error || "Something went wrong."), { link: data.link });
  return data;
}
const attempt = f => async (...a) => { try { return await f(...a); } catch (e) { toast(e.message); } };

/* ---- settings ---------------------------------------------------------- */

const spec = key => S.hello.settings.find(s => s.key === key);
const GROUP = { ch1: "Channel 1", ch2: "Channel 2", ch3: "Channel 3", ch4: "Channel 4", time: "Time", trig: "Trigger", acq: "Acquisition", disp: "Scope display" };
const unitOf = n => ({ VOLT: "V", AMP: "A", WATT: "W" })[S.state[`ch${n}.unit`]] ?? "";
const trigChannel = () => Number((/^CHAN(\d)/.exec(S.state["trig.source"]) || [])[1]) || 0;

function unitFor(s) {
  if (s.unit === "/div") return unitOf(Number(s.group[2])) + "/div";
  if (s.key.endsWith(".offset") && s.group.startsWith("ch")) return unitOf(Number(s.group[2]));
  if (s.key === "trig.level") return trigChannel() ? unitOf(trigChannel()) : "";
  return s.unit;
}
function shown(key) {
  const s = spec(key), v = S.state[key];
  if (v === undefined) return "–";
  if (s.kind === "bool") return v ? "On" : "Off";
  if (s.kind === "memory") return v === "AUTO" ? "Auto" : points(v);
  if (s.options) return (s.options.find(o => o.value === v) || { label: String(v) }).label;
  if (s.kind === "ratio") return v + "×";
  if (s.unit === "s/div") return si(v, "s/div");
  return si(v, unitFor(s), 4);
}
const points = v => v >= 1e6 ? v / 1e6 + " Mpts" : v >= 1e3 ? v / 1e3 + " kpts" : v + " pts";

const put = attempt(async (key, value) => {
  S.state[key] = value; S.pending++; paint();
  try { Object.assign(S.state, (await api("set", { key, value })).state); }
  finally { S.pending--; paint(); }
});

function ladder(key) {
  if (key === "time.scale") return S.hello.time_steps;
  return S.hello.volt_steps.map(v => v * S.state[key.replace("scale", "ratio")]);
}
/* dir > 0 zooms out: more volts or seconds per division. */
function step(key, dir) {
  const list = ladder(key), now = S.state[key];
  let i = list.findIndex(v => v >= now * 0.999);
  if (i < 0) i = list.length - 1;
  if (dir > 0 && Math.abs(list[i] - now) > now * 0.001) i--;
  const next = list[Math.min(list.length - 1, Math.max(0, i + dir))];
  if (next !== now) put(key, Number(next.toPrecision(6)));
}

function numberInput(key) {
  const s = spec(key);
  const input = el("input", { value: shown(key), "data-key": key, inputMode: "text", onfocus: () => input.select() });
  const send = () => {
    const v = parseSI(input.value);
    if (v === null) { toast("Enter a number, for example 20m or 1.5"); input.value = shown(key); }
    else if (input.value !== shown(key)) put(key, v);
  };
  input.onchange = send;
  input.setAttribute("aria-label", s.label);
  return input;
}

function control(key) {
  const s = spec(key), v = S.state[key];
  if (s.kind === "bool")
    return el("div.sw", { "data-field": key }, el("span", {}, s.label),
      el("button", { role: "switch", "aria-checked": String(!!v), "aria-label": s.label, "data-key": key, onclick: () => put(key, !v) }));
  let body;
  if (s.kind === "vscale" || s.kind === "tscale")
    body = el("div.row", {}, el("button", { "data-key": key + "-", "aria-label": "Zoom in", onclick: () => step(key, -1) }, "−"), numberInput(key),
      el("button", { "data-key": key + "+", "aria-label": "Zoom out", onclick: () => step(key, 1) }, "+"));
  else if (s.kind === "float")
    body = el("div.row", {}, numberInput(key), /offset|level/.test(key) &&
      el("button", { "data-key": key + "0", onclick: () => put(key, 0) }, "Zero"));
  else if (s.kind === "ratio" || s.kind === "memory" || s.options.length > 6) {
    const list = s.kind === "ratio" ? S.hello.ratios.map(r => ({ value: r, label: r + "×" }))
      : s.kind === "memory" ? [{ value: "AUTO", label: "Auto" }, ...S.memory.map(m => ({ value: m, label: points(m) }))] : s.options;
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

function paintDeck() {
  const st = S.state, on = !!S.conn;
  const cards = [el("div.runs", {},
    el("button.big", { disabled: !on, onclick: () => act(running() ? "stop" : "run"), "data-key": "run" }, running() ? "Stop" : "Run"),
    el("button.big", { disabled: !on, onclick: () => act("single"), "data-key": "single" }, "Single"),
    el("button", { disabled: !on, onclick: () => act("force"), "data-key": "force" }, "Force trigger"),
    el("button", { disabled: !on, onclick: () => act("auto"), "data-key": "auto", title: "Let the scope choose its settings" }, "Auto set"))];
  const card = (group, title, value, detail, opt = {}) => el(`div.card${S.sel === group ? ".sel" : ""}${opt.off ? ".off" : ""}`, {},
    opt.mark && el("i.mark", { style: "background:" + opt.mark }),
    el("button.pick", { "data-key": "card" + group, "aria-pressed": String(S.sel === group), onclick: () => { S.sel = group; paint(true); } },
      el("span.t", {}, title), el("span.v", {}, on ? value : "–"), el("span.d", {}, on ? detail : "")),
    on && opt.foot);
  const pair = key => el("div.pair", {}, el("button", { "aria-label": "Zoom in", "data-key": "d" + key + "-", onclick: () => step(key, -1) }, "−"),
    el("button", { "aria-label": "Zoom out", "data-key": "d" + key + "+", onclick: () => step(key, 1) }, "+"));
  for (const n of CH) {
    const k = `ch${n}.`, shownNow = st[k + "on"];
    const probe = probeOf(n);
    cards.push(card(`ch${n}`, `CH${n}`, shownNow ? shown(k + "scale") : "Off",
      shownNow ? [shown(k + "coupling"), st[k + "bandwidth"] === "20M" && "20 MHz", probe ? probe.name : shown(k + "ratio")].filter(Boolean).join(", ") : probe ? probe.name : "",
      { mark: colour(n), off: !shownNow, foot: shownNow ? pair(k + "scale") : el("div.pair", {}, el("button", { style: "font-size:15px", "data-key": "on" + n, onclick: () => { S.sel = `ch${n}`; put(k + "on", true); } }, "Show")) }));
  }
  cards.push(card("time", "Time", shown("time.scale"), "Position " + shown("time.offset"), { foot: pair("time.scale") }));
  cards.push(card("trig", "Trigger", st["trig.mode"] === "EDGE" ? shown("trig.level") : shown("trig.mode"),
    `${shown("trig.source")}, ${shown("trig.slope").toLowerCase()}, ${shown("trig.sweep").toLowerCase()}`, { mark: trigChannel() ? colour(trigChannel()) : null }));
  cards.push(card("acq", "Acquisition", shown("acq.type"), `${shown("acq.memory")}, ${si(st["acq.rate"], "Sa/s")}`));
  cards.push(card("disp", "Display", shown("disp.type"), "Persistence " + shown("disp.persist").toLowerCase()));
  swap($("deck"), cards);
}

/* Replace children, but keep keyboard focus on the same control. */
function swap(box, kids) {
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

let panelKey = "";
function paintPanel(force) {
  const box = $("panel");
  if (!S.conn) { panelKey = ""; box.replaceChildren(el("p.soft", {}, "The settings of the scope appear here once it is connected.")); return; }
  const group = S.sel, keys = S.hello.settings.filter(s => s.group === group).map(s => s.key);
  const now = JSON.stringify([group, keys.map(k => S.state[k]), S.memory, trigChannel(), S.hello.probes.length, S.hello.prefs.channel_probes]);
  const typing = box.contains(document.activeElement) && document.activeElement.tagName === "INPUT";
  if (!force && (now === panelKey || typing)) return;
  panelKey = now;
  const n = group.startsWith("ch") ? Number(group[2]) : 0;
  const kids = [el("header", {}, n ? el("i", { style: `width:18px;height:18px;border-radius:4px;background:${colour(n)}` }) : null, el("h2", {}, GROUP[group]))];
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

function measureScreen(n) {
  const t = S.traces[n]; if (!t || !t.codes.length) return null;
  const v = t.codes.map(c => (c - t.zero) * t.yinc), N = v.length;
  let lo = Infinity, hi = -Infinity, sum = 0, sq = 0;
  for (const x of v) { lo = Math.min(lo, x); hi = Math.max(hi, x); sum += x; sq += x * x; }
  const mean = sum / N, band = (hi - lo) * 0.2;
  let state = 0, first = null, last = 0, count = 0;
  v.forEach((x, i) => { if (x > mean + band) { if (state < 0) { if (first === null) first = i; last = i; count++; } state = 1; } else if (x < mean - band) state = -1; });
  return { "Peak to peak": hi - lo, Highest: hi, Lowest: lo, Mean: mean, RMS: Math.sqrt(sq / N),
    Frequency: count > 1 && band > 3 * t.yinc ? (count - 1) / ((last - first) * t.dt) : NaN, clipped: t.codes.some(c => c <= 0 || c >= 255) };
}

function paintStrip() {
  const n = S.sel.startsWith("ch") ? Number(S.sel[2]) : CH.find(c => S.traces[c]), m = S.conn && n && S.state[`ch${n}.on`] && measureScreen(n);
  if (!m) return $("strip").replaceChildren(el("span.soft", {}, S.conn && n ? `Channel ${n} is off.` : ""));
  const u = unitOf(n);
  $("strip").replaceChildren(el("span.tag", { style: "background:" + colour(n) }, "CH" + n),
    ...Object.entries(m).filter(([k]) => k !== "clipped").map(([k, v]) => el("span", {}, el("span.soft", {}, k), el("b", {}, si(v, k === "Frequency" ? "Hz" : u)))),
    m.clipped ? el("span.note.warn", { style: "padding:2px 10px" }, "Off the screen range: choose more " + u + "/div") : "");
}

function paintTop() {
  const lamp = $("lamp"), s = S.status, label = !S.conn ? "Not connected" : { STOP: "Stopped", WAIT: "Waiting for trigger", TD: "Triggered", RUN: "Running", AUTO: "Running, no trigger" }[s] || "Running";
  lamp.dataset.s = !S.conn ? "" : s === "STOP" ? "stop" : s === "WAIT" ? "wait" : "run";
  lamp.lastChild.textContent = label;
  $("link").textContent = S.conn ? (S.conn.demo ? "Simulated scope" : `${S.conn.model} at ${S.conn.host}`) : "Connect";
  $("acqline").textContent = S.conn ? `${si(S.state["acq.rate"], "Sa/s")}, ${shown("acq.memory")}, ${si(S.state["time.scale"] * 12, "s")} across the screen` : "";
}

function paint(force) {
  if (!S.hello) return;
  paintTop();
  if (S.view === "scope") { paintDeck(); paintPanel(force); paintStrip(); drawScreen(); }
}

/* ---- the live screen --------------------------------------------------- */

const canvas = $("screen");
let grab = null, dims = { w: 1, h: 1 };
const Yof = div => dims.h / 2 - div * dims.h / 8.6;
const divAt = y => (dims.h / 2 - y) / (dims.h / 8.6);
const Xof = t => dims.w / 2 + (t - S.state["time.offset"]) / S.state["time.scale"] * dims.w / 12;
const timeAt = x => S.state["time.offset"] + (x - dims.w / 2) / (dims.w / 12) * S.state["time.scale"];
const levelDiv = () => { const n = trigChannel(); return n ? (S.state["trig.level"] + S.state[`ch${n}.offset`]) / S.state[`ch${n}.scale`] : 0; };
const ink = n => css("--c" + n);

function flag(g, x, y, text, fill, left) {
  g.fillStyle = fill; g.beginPath();
  const d = left ? 1 : -1;
  g.moveTo(x, y - 10); g.lineTo(x + d * 18, y - 10); g.lineTo(x + d * 27, y); g.lineTo(x + d * 18, y + 10); g.lineTo(x, y + 10); g.fill();
  g.fillStyle = "#10272e"; g.textAlign = "center"; g.fillText(text, x + d * 11, y + 1);
}

function drawScreen() {
  const { g, w, h } = fit(canvas); dims = { w, h };
  g.strokeStyle = css("--grid"); g.lineWidth = 1;
  for (let i = 1; i < 12; i++) { g.beginPath(); g.moveTo(i * w / 12, 0); g.lineTo(i * w / 12, h); g.globalAlpha = i === 6 ? 1 : 0.55; g.stroke(); }
  for (let i = -4; i <= 4; i++) { g.beginPath(); g.moveTo(0, Yof(i)); g.lineTo(w, Yof(i)); g.globalAlpha = i ? 0.55 : 1; g.stroke(); }
  g.globalAlpha = 1;
  if (!S.conn || S.state["time.scale"] === undefined) return;
  const st = S.state, sel = S.sel.startsWith("ch") && st[S.sel + ".on"] ? Number(S.sel[2]) : 0;
  const order = CH.filter(n => st[`ch${n}.on`] && n !== sel); if (sel) order.push(sel);
  for (const n of order) {
    const t = S.traces[n]; if (!t) continue;
    g.strokeStyle = ink(n); g.lineWidth = n === sel ? 1.9 : 1.4; g.lineJoin = "round"; g.beginPath();
    const off = st[`ch${n}.offset`], sc = st[`ch${n}.scale`];
    t.codes.forEach((c, i) => g.lineTo(Xof(t.t0 + i * t.dt), Yof(((c - t.zero) * t.yinc + off) / sc)));
    g.stroke();
  }
  g.fillStyle = css("--dim"); g.textAlign = "center";
  for (let i = 1; i < 12; i++) if (i % 2 === 0) g.fillText(si(Number((st["time.offset"] + (i - 6) * st["time.scale"]).toPrecision(6)), "s"), i * w / 12, h - 9);
  if (sel) { g.textAlign = "left"; g.fillStyle = ink(sel); for (let i = -3; i <= 3; i++) g.fillText(si(Number((i * st[`ch${sel}.scale`] - st[`ch${sel}.offset`]).toPrecision(6)), unitOf(sel)), 34, Yof(i) - 8); }
  for (const n of order) flag(g, 0, Math.min(h - 11, Math.max(11, Yof(st[`ch${n}.offset`] / st[`ch${n}.scale`]))), n, ink(n), true);
  if (st["trig.mode"] === "EDGE" && trigChannel()) {
    const y = Math.min(h - 11, Math.max(11, Yof(levelDiv())));
    if (grab?.kind === "level") { g.strokeStyle = ink(trigChannel()); g.setLineDash([6, 5]); g.beginPath(); g.moveTo(0, y); g.lineTo(w, y); g.stroke(); g.setLineDash([]); g.textAlign = "right"; g.fillStyle = ink(trigChannel()); g.fillText(shown("trig.level"), w - 36, y - 11); }
    flag(g, w, y, "T", ink(trigChannel()), false);
  }
  const tx = Math.min(w - 8, Math.max(8, Xof(0)));
  g.fillStyle = css("--glow"); g.beginPath(); g.moveTo(tx - 8, 0); g.lineTo(tx + 8, 0); g.lineTo(tx, 11); g.fill();
  if (S.cursors) drawCursors(g, sel || order[0]);
}

function drawCursors(g, n) {
  const c = S.cursors, { w } = dims; g.strokeStyle = g.fillStyle = css("--glow"); g.lineWidth = 1.2;
  c.x.forEach((f, i) => { g.beginPath(); g.moveTo(f * w, 0); g.lineTo(f * w, dims.h); g.stroke(); g.textAlign = "left"; g.fillText("AB"[i], f * w + 5, 22); });
  const t = S.traces[n], at = f => { const time = timeAt(f * w); if (!t) return [time, NaN]; const i = Math.round((time - t.t0) / t.dt); return [time, i >= 0 && i < t.codes.length ? (t.codes[i] - t.zero) * t.yinc : NaN]; };
  const [a, b] = c.x.map(at), dt = b[0] - a[0], u = n ? unitOf(n) : "";
  const lines = [`A  ${si(a[0], "s", 4)}   ${si(a[1], u)}`, `B  ${si(b[0], "s", 4)}   ${si(b[1], u)}`, `B − A  ${si(dt, "s", 4)}   ${si(b[1] - a[1], u)}   ${dt ? si(1 / Math.abs(dt), "Hz", 4) : ""}`];
  const tw = Math.max(...lines.map(l => g.measureText(l).width)) + 24;
  g.fillStyle = css("--glow"); g.fillRect(w - tw - 38, 12, tw, 68); g.fillStyle = "#10272e"; g.textAlign = "left";
  lines.forEach((l, i) => g.fillText(l, w - tw - 26, 27 + i * 20));
}

const spot = e => { const b = canvas.getBoundingClientRect(); return [e.clientX - b.left, e.clientY - b.top]; };
function target(x, y) {
  if (S.cursors) { const i = S.cursors.x.findIndex(f => Math.abs(f * dims.w - x) < 9); if (i >= 0) return { kind: "cursor", i }; }
  if (x > dims.w - 34 && trigChannel() && Math.abs(y - Yof(levelDiv())) < 18) return { kind: "level" };
  const on = CH.filter(n => S.state[`ch${n}.on`]);
  if (x < 34) { const n = on.find(c => Math.abs(y - Yof(S.state[`ch${c}.offset`] / S.state[`ch${c}.scale`])) < 14); if (n) return { kind: "offset", n }; }
  let best = null, dist = 14;
  for (const n of on) { const t = S.traces[n]; if (!t) continue; const i = Math.round((timeAt(x) - t.t0) / t.dt), c = t.codes[i]; if (c === undefined) continue;
    const d = Math.abs(y - Yof(((c - t.zero) * t.yinc + S.state[`ch${n}.offset`]) / S.state[`ch${n}.scale`])); if (d < dist) { dist = d; best = n; } }
  return best ? { kind: "offset", n: best } : { kind: "time" };
}
canvas.onpointerdown = e => {
  if (!S.conn) return;
  const [x, y] = spot(e); grab = { ...target(x, y), x, y, moved: false };
  if (grab.kind === "offset") { grab.from = S.state[`ch${grab.n}.offset`]; S.sel = `ch${grab.n}`; }
  if (grab.kind === "time") grab.from = S.state["time.offset"];
  canvas.setPointerCapture(e.pointerId); S.pending++; paint();
};
canvas.onpointermove = e => {
  if (!S.conn) return;
  const [x, y] = spot(e);
  if (!grab) { canvas.style.cursor = { cursor: "ew-resize", level: "ns-resize", offset: "ns-resize", time: "grab" }[target(x, y).kind]; return; }
  if (Math.hypot(x - grab.x, y - grab.y) > 3) grab.moved = true;
  if (!grab.moved) return;
  const st = S.state, snap = (v, unit) => Number((Math.round(v / unit * 50) / 50 * unit).toPrecision(6));
  if (grab.kind === "cursor") S.cursors.x[grab.i] = Math.min(1, Math.max(0, x / dims.w));
  if (grab.kind === "offset") st[`ch${grab.n}.offset`] = snap(grab.from + (divAt(y) - divAt(grab.y)) * st[`ch${grab.n}.scale`], st[`ch${grab.n}.scale`]);
  if (grab.kind === "level") { const n = trigChannel(); st["trig.level"] = snap(divAt(y) * st[`ch${n}.scale`] - st[`ch${n}.offset`], st[`ch${n}.scale`]); }
  if (grab.kind === "time") st["time.offset"] = snap(grab.from - (x - grab.x) / (dims.w / 12) * st["time.scale"], st["time.scale"]);
  drawScreen(); paintDeck();
};
canvas.onpointerup = canvas.onpointercancel = () => {
  if (!grab) return;
  const g = grab; grab = null; S.pending--;
  const key = { offset: `ch${g.n}.offset`, level: "trig.level", time: "time.offset" }[g.kind];
  if (g.moved && key) put(key, S.state[key]); else paint();
};
let wheelAt = 0;
canvas.addEventListener("wheel", e => {
  if (!S.conn) return; e.preventDefault();
  if (e.timeStamp - wheelAt < 110) return; wheelAt = e.timeStamp;
  const dir = (e.deltaY || e.deltaX) > 0 ? 1 : -1;
  step(e.shiftKey && S.sel.startsWith("ch") ? S.sel + ".scale" : "time.scale", dir);
}, { passive: false });
new ResizeObserver(() => S.hello && drawScreen()).observe(canvas);

async function live() {
  for (;;) {
    if (!S.conn || S.view !== "scope" || document.hidden) { await sleep(150); continue; }
    try {
      const d = await api("live");
      if (!d.busy && !S.pending) { S.state = d.state; S.memory = d.memory_options; if (d.status !== "WAIT") S.traces = d.traces; }
      if (!d.busy) S.status = d.status;
      paint(); S.fails = 0;
    } catch (e) {
      if (e.gone || ++S.fails > 3) { S.conn = null; S.traces = {}; paint(true); blank(e.message); }
      await sleep(600);
    }
    await sleep(25);
  }
}
const sleep = ms => new Promise(r => setTimeout(r, ms));

function blank(problem) {
  $("blank").replaceChildren(...(S.conn ? [] : [el("h2", {}, problem ? "The connection was lost" : "Connect your scope"),
    el("p", {}, problem || "Use a network cable between the scope and your network. You can also look around first with a simulated scope."),
    el("div", {}, el("button.go", { onclick: connectDialog }, "Connect"), el("button", { onclick: () => connect({ demo: true }) }, "Try the simulated scope"))]));
}

/* ---- connecting -------------------------------------------------------- */

const connect = attempt(async body => {
  toast(body.demo ? "Starting the simulated scope" : "Connecting");
  S.conn = null;
  const c = await api("connect", body);
  S.conn = c; S.fails = 0; S.traces = {}; $("toast").classList.remove("on");
  if (!body.demo) S.hello.prefs.host = c.host;
  $("dlg").close(); blank();
  const d = await api("live"); S.state = d.state; S.memory = d.memory_options; S.status = d.status; S.traces = d.traces;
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
      S.conn && el("button", { type: "button", onclick: attempt(async () => { await api("disconnect", {}); S.conn = null; S.status = ""; S.traces = {}; $("dlg").close(); blank(); paint(true); if (S.view === "tests") paintTests(); }) }, "Disconnect"), closer("Close"))));
  host.focus();
}

/* ---- find anything ----------------------------------------------------- */

function commands() {
  const out = [];
  for (const s of S.hello.settings) out.push({ text: `${GROUP[s.group]}: ${s.label}`, words: `${s.words} ${s.group} ${(s.options || []).map(o => o.label).join(" ")}`, right: S.conn ? shown(s.key) : "", go: () => reveal(s.group, s.key) });
  for (const n of CH) out.push({ text: `Channel ${n}: Probe`, words: `probe clamp current ch${n}`, right: probeOf(n)?.name || "", go: () => reveal(`ch${n}`, `ch${n}.probe`) });
  for (const [k, t, w] of [["run", "Run", "start"], ["stop", "Stop", "freeze hold"], ["single", "Single recording", "one shot once"], ["force", "Force trigger", "now"], ["auto", "Auto set", "automatic autoscale setup"], ["clear", "Clear the scope's screen", "erase"]])
    out.push({ text: t, words: w, right: "Action", go: () => act(k) });
  out.push({ text: "Cursors", words: "measure delta time difference", right: "Screen", go: toggleCursors }, { text: "Save the scope's screen as an image", words: "screenshot png export", right: "Screen", go: shot },
    { text: "Connect a scope", words: "network ip lan find", right: "", go: connectDialog }, { text: "Add a probe", words: "current clamp new custom", right: "", go: () => probeDialog({}) }, { text: "Manage probes", words: "calibration clamp edit", right: "", go: probesDialog });
  for (const t of S.hello.sequences) out.push({ text: `Test: ${t.name}`, words: t.about + " sequence", right: "Test", go: () => { S.test = t.id; S.result = null; show("tests"); } });
  return out;
}
let hits = [], hit = 0;
function search() {
  const words = $("q").value.toLowerCase().split(/\s+/).filter(Boolean);
  hits = commands().map(c => { const name = c.text.toLowerCase(), all = name + " " + c.words.toLowerCase();
    return { c, score: words.every(w => all.includes(w)) ? words.reduce((s, w) => s + (name.includes(w) ? 2 : 1), 0) + (S.sel && c.text.startsWith(GROUP[S.sel]) ? 0.5 : 0) : -1 }; })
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
function reveal(group, key) {
  show("scope"); S.sel = group; paint(true);
  const f = document.querySelector(`[data-field="${key}"]`); if (!f) return;
  f.classList.add("f", "hit"); f.scrollIntoView({ block: "center" }); (f.querySelector("[aria-pressed=true]") || f.querySelector("input,select,button"))?.focus();
  setTimeout(() => f.classList.remove("hit"), 1700);
}
function toggleCursors() { show("scope"); S.cursors = S.cursors ? null : { x: [0.35, 0.65] }; $("cursors").setAttribute("aria-pressed", String(!!S.cursors)); drawScreen(); }
const save = attempt(async path => {
  const res = await fetch("/api/" + path);
  if (!res.ok) throw new Error((await res.json()).error);
  const name = /filename="(.+)"/.exec(res.headers.get("Content-Disposition"))[1], url = URL.createObjectURL(await res.blob());
  el("a", { href: url, download: name }).click(); setTimeout(() => URL.revokeObjectURL(url), 5000); toast("Saved as " + name);
});
const shot = () => save("screenshot");

/* ---- probes ------------------------------------------------------------ */

const probesChanged = r => { S.hello.probes = r.probes; paint(true); if (S.view === "tests") paintTests(); };
function probesDialog() {
  const line = p => el("tr", {}, el("td", {}, p.name, el("br"), el("small.soft", {}, `${si(p.volts_per_unit, "V")} per ${p.unit}, ±${+(p.gain_error * 100).toFixed(2)} % ±${si(p.offset_error, p.unit)}` + (p.calibration ? `, corrected ×${p.calibration.gain.toFixed(4)} on ${p.calibration.date}` : ""))),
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
    probesChanged(await api("probes/save", { ...(own ? { id: p.id } : {}), name: f.name.value, quantity: f.quantity.value, volts_per_unit: n("volts"), gain_error: (n("gain") || 0) / 100, offset_error: n("offset") || 0, bandwidth: n("band"), max: n("max"), dc: f.dc.checked, note: f.note.value, checked: "entered by hand" }));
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
const currentTest = () => S.hello.sequences.find(t => t.id === S.test) || S.hello.sequences[0];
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

function paintList() {
  const own = S.hello.sequences.filter(t => t.origin === "own"), item = t =>
    el("button.item", { "aria-current": String(!S.result && t.id === currentTest().id), disabled: active(), "data-key": "t" + t.id, onclick: () => { S.test = t.id; S.result = null; paintTests(); } }, t.name);
  swap($("testlist"), [el("h3", {}, "Tests"), S.hello.sequences.filter(t => t.origin !== "own").map(item),
    own.length ? [el("h3", {}, "Your tests"), own.map(item)] : null,
    S.hello.broken.map(b => el("button.item", { onclick: () => editor(b.text, b.file) }, b.file, el("small", {}, "Contains a mistake"))),
    el("h3", {}, "Results"), S.hello.runs.length ? [...S.hello.runs].reverse().map(r => el("button.item", { "aria-current": String(S.result?.run === r.run), disabled: active(), "data-key": "r" + r.run, onclick: attempt(() => openResult(r.run)) },
      r.name, el("small", {}, `${WORD[r.overall]}, ${new Date(r.started * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}. ${r.headline}`))) : el("small.soft", {}, "Results of this session appear here."),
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
    const d = await api("run/open", e.target.files[0]); S.hello.runs.push(d); S.result = d; S.zoom = null; paintTests();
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
    ...figs, el("p.soft", {}, "Drag across a graph to zoom in. Double-click to see everything again."),
    el("table", {}, el("tr", {}, el("th", {}, "Result"), el("th.n", {}, "Value"), el("th.n", {}, "Uncertainty")), r.results.map(m => el("tr", {}, el("td", {}, m.label, m.error && el("small.soft", {}, " " + m.error)), el("td.n", {}, el("b", {}, m.text)), el("td.n.soft", {}, m.spread_text ? "± " + m.spread_text : "")))),
    el("p.soft", {}, "The uncertainty adds the data sheet errors of the probe and the scope."),
    el("div.acts", {}, el("button", { onclick: () => save(link("run/report")) }, "Save report"), el("button", { onclick: () => save(link("run/recording")) }, "Save recording")));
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
  if (active() && view === "scope") return toast("A test is running. Cancel it to go back to the scope.");
  S.view = view;
  for (const b of document.querySelectorAll("nav button")) b.setAttribute("aria-pressed", String(b.dataset.view === view));
  $("scope").hidden = view !== "scope"; $("tests").hidden = view !== "tests";
  if (view === "tests") paintTests(); else paint(true);
}
document.querySelectorAll("nav button").forEach(b => b.onclick = () => show(b.dataset.view));
$("find").onclick = openFind; $("link").onclick = connectDialog; $("shot").onclick = shot; $("cursors").onclick = toggleCursors;
$("lamp").onclick = () => !S.conn ? connectDialog() : active() ? toast("A test is running.") : act(running() ? "stop" : "run");
$("help").onclick = () => dialog("Shortcuts", el("div.body", {}, el("table", {}, [["Ctrl K or /", "Find any setting, action or test"], ["Space", "Run or stop"], ["S", "Single recording"], ["1 to 4", "Select a channel; press again to show or hide it"], ["T", "Trigger settings"], ["C", "Cursors"], ["Scroll", "Change time per division"], ["Shift and scroll", "Change the scale of the selected channel"], ["Drag a trace", "Move it up or down"], ["Drag T at the right edge", "Trigger level"], ["Drag the background", "Move through time"]].map(([a, b]) => el("tr", {}, el("td", {}, el("b", {}, a)), el("td", {}, b)))), el("p.soft", {}, `ScopeDeck ${S.hello.version}. Free software under the GNU General Public License, version 3 or later, without any warranty. `, el("a", { href: "https://github.com/Kwabratseur/scopedeck", target: "_blank", rel: "noopener" }, "Source code")), el("div.acts", {}, closer("Close"))));
$("palette").onclick = e => { if (e.target === $("palette")) $("palette").close(); };
document.addEventListener("keydown", e => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); return openFind(); }
  if (e.ctrlKey || e.metaKey || e.altKey || document.querySelector("dialog[open]") || /INPUT|SELECT|TEXTAREA/.test(document.activeElement.tagName)) return;
  if (e.key === "/") { e.preventDefault(); return openFind(); }
  if (S.view !== "scope" || !S.conn) return;
  if (e.key === " " && document.activeElement.tagName !== "BUTTON") { e.preventDefault(); act(running() ? "stop" : "run"); }
  else if (e.key === "s") act("single");
  else if (e.key === "t") { S.sel = "trig"; paint(true); }
  else if (e.key === "c") toggleCursors();
  else if (/^[1-4]$/.test(e.key)) { const g = "ch" + e.key; if (S.sel === g) put(g + ".on", !S.state[g + ".on"]); else { S.sel = g; paint(true); } }
});

(async () => {
  try { S.hello = await api("hello"); } catch (e) { return toast(e.message); }
  S.conn = S.hello.connection;
  if (S.conn) Object.assign(S, await api("live").then(d => d.busy ? {} : { state: d.state, traces: d.traces, status: d.status, memory: d.memory_options }));
  await document.fonts.ready;
  blank(); paint(true); live();
  new EventSource("/api/events");
  if (S.hello.prefs.host && !S.conn) $("blank").querySelector("div").prepend(el("button.go", { onclick: () => connect({ host: S.hello.prefs.host }) }, "Connect to " + S.hello.prefs.host));
})();
