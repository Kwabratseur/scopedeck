/* SPDX-License-Identifier: GPL-3.0-or-later */
"use strict";
/* Measurements, spectrum, maths, references and decoders, and the recording view.
   All of it works the same on the live screen and on a recording. */

const ANALYSIS = { measure: "Measure", spectrum: "Spectrum", maths: "Maths", decode: "Decode" };
const nameOf = id => id.toUpperCase();
const meterOf = name => S.hello.meters.find(m => m.name === name);

/* Every signal a function can use now. */
function sources() {
  const ch = recorded() ? Object.keys(S.rec?.info.channels || {}) : CH.filter(n => S.state[`ch${n}.on`]).map(n => "ch" + n);
  return [...ch, ...Object.keys(S.work.maths).sort(), ...Object.keys(frame().refs || {})];
}
function frameQuery() {
  const q = new URLSearchParams(), c = S.gated && cursorTimes();
  if (c) { q.set("ga", Math.min(...c)); q.set("gb", Math.max(...c)); }
  if (S.band[0] !== null) { q.set("fa", S.band[0]); q.set("fb", S.band[1]); }
  q.set("selected", frame().traces[S.sel] ? S.sel : sources()[0] || "ch1");
  return q;
}
const setWork = attempt(async patch => {
  const before = S.work;
  S.work = { ...S.work, ...patch }; S.pending++; paint(true);
  try { S.work = (await api("work", S.work)).work; } catch (e) { S.work = before; throw e; } finally { S.pending--; if (recorded()) refreshRec(); paint(true); }
});

function toggleCursors(force) {
  if (S.view === "tests") show("scope");
  if (recorded()) { if (!S.rec) return; const s = S.rec.state; S.rec.cursors = S.rec.cursors && force !== true ? null : [-2, 2].map(k => s["time.offset"] + k * s["time.scale"]); }
  else S.cursors = S.cursors && force !== true ? null : [0.35, 0.65];
  if (!cursorTimes()) S.gated = false;
  if (recorded()) refreshRec();
  paint(true);
}

/* ---- the panels -------------------------------------------------------- */

const pickSource = (label, value, choose, { none, key = label } = {}) => el("div.f", {}, el("span.l", {}, label), el("div.seg", { role: "group", "aria-label": label },
  none && el("button", { "aria-pressed": String(!value), "data-key": key + "none", onclick: () => choose("") }, none),
  [...new Set([...sources(), ...(value ? [value] : [])])].map(id => el("button.src", { "aria-pressed": String(id === value), "data-key": key + id, onclick: () => choose(id) }, swatch(id), nameOf(id)))));
const pickOne = (label, value, options, choose, hint) => el("div.f", {}, el("span.l", {}, label), options.length > 5
  ? el("select", { "data-key": label, "aria-label": label, onchange: e => choose(options[e.target.selectedIndex].value) }, options.map(o => el("option", { selected: o.value === value }, o.label)))
  : el("div.seg", { role: "group", "aria-label": label }, options.map(o => el("button", { "aria-pressed": String(o.value === value), "data-key": label + o.value, onclick: () => choose(o.value) }, o.label))), hint && el("small", {}, hint));
const toggle = (label, on, change, key) => el("div.sw", {}, el("span", {}, label), el("button", { role: "switch", "aria-checked": String(!!on), "aria-label": label, "data-key": key || label, onclick: () => change(!on) }));
const quiet = (text, onclick, key) => el("button.quiet", { onclick, "data-key": key || text }, text);

let analysisKey = "";
function paintAnalysis(box, force, typing) {
  panelKey = "";
  const key = JSON.stringify([S.view, S.sel, S.work, sources(), S.gated, !!cursorTimes(), S.source, S.source2, S.extra, frame().problems, S.rec?.info.title]);
  if (force || key !== analysisKey && !typing) {
    analysisKey = key;
    swap(box, [el("header", {}, el("h2", {}, { measure: "Measurements", spectrum: "Spectrum", maths: "Maths and references", decode: "Decoders" }[S.sel])), PANELS[S.sel]()]);
  }
  LIVE[S.sel]?.(box.querySelector(".live"));
}

const gatePick = () => pickOne("Look at", S.gated && cursorTimes() ? "gate" : "all", [{ value: "all", label: "The whole screen" }, { value: "gate", label: "Between cursors" }], v => {
  S.gated = v === "gate"; if (S.gated && !cursorTimes()) toggleCursors(true); if (recorded()) refreshRec(); paint(true);
});

const PANELS = {
  measure() {
    const list = sources(); if (!list.includes(S.source)) S.source = list[0];
    if (!list.includes(S.source2) || S.source2 === S.source) S.source2 = list.find(id => id !== S.source);
    const same = (m, name, src) => m.name === name && m.sources.join() === src.join(), groups = [...new Set(S.hello.meters.map(m => m.group))];
    const flip = (name, src) => { const all = S.work.measures, on = all.some(m => same(m, name, src)); setWork({ measures: on ? all.filter(m => !same(m, name, src)) : [...all, { name, sources: src }] }); };
    return [el("div.live"), gatePick(),
      S.work.measures.length ? el("div.acts", {}, !recorded() && el("button", { "data-key": "reset", onclick: attempt(() => api("work/reset", {})) }, "Restart statistics"), quiet("Remove all", () => setWork({ measures: [] }))) : el("p.soft", {}, "Choose below what you want to follow. You then also get the lowest, highest and mean value and a trend."),
      pickSource("Measure on", S.source, id => { S.source = id; paint(true); }),
      groups.map(group => {
        const two = group === "Between two signals"; if (two && !S.source2) return null;
        const src = two ? [S.source, S.source2] : [S.source];
        return el("div.f", {}, el("span.l", {}, group), two && el("div.row", {}, el("span.soft", { style: "align-self:center" }, `From ${nameOf(S.source)} to`), el("select", { "aria-label": "Second signal", "data-key": "source2", onchange: e => { S.source2 = e.target.value; paint(true); } }, list.filter(id => id !== S.source).map(id => el("option", { value: id, selected: id === S.source2 }, nameOf(id))))),
          el("div.seg.wrap", { role: "group", "aria-label": group }, S.hello.meters.filter(m => m.group === group).map(m =>
            el("button", { "aria-pressed": String(S.work.measures.some(x => same(x, m.name, src))), "data-key": "m" + m.name, title: m.hint, onclick: () => flip(m.name, src) }, m.label))));
      })];
  },
  spectrum() {
    const c = S.work.spectrum, set = patch => { S.band = "source" in patch || "log" in patch ? [null, null] : S.band; setWork({ spectrum: { ...c, ...patch } }); };
    return [toggle("Show the spectrum", c.on, on => set({ on })), el("div.live"),
      pickSource("Spectrum of", c.source, source => set({ source, on: true })), gatePick(),
      pickOne("Height", c.db, [{ value: true, label: "Decibel" }, { value: false, label: "Linear" }], db => set({ db })),
      pickOne("Frequency axis", c.log, [{ value: false, label: "Linear" }, { value: true, label: "Logarithmic" }], log => set({ log })),
      pickOne("Window", c.window, S.hello.windows, window => set({ window }), "Flat top reads heights best, Blackman-Harris shows small lines next to large ones."),
      pickOne("Average of", c.average, [1, 4, 16, 64].map(v => ({ value: v, label: v === 1 ? "Off" : String(v) })), average => set({ average }), "Averaging lowers the noise. In a recording it takes shorter parts, so lines become wider."),
      el("p.soft", {}, `Heights are RMS values${c.db ? ", with 0 dB at 1 " + (frame().spectrum?.unit || "V") : ""}. Scroll over the spectrum to zoom, drag to move, double-click to see everything.`)];
  },
  maths() {
    const all = S.work.maths, traces = Object.keys(frame().traces), refs = frame().refs || {}, free = ["m1", "m2", "m3", "m4"].find(k => !all[k]);
    const change = (id, patch) => setWork({ maths: { ...all, [id]: { ...all[id], ...patch } } });
    const add = text => { if (!free) return toast("All four maths channels are in use. Remove one first."); setWork({ maths: { ...all, [free]: { text, on: true, unit: "" } } }).then(() => $("panel").querySelector(`[data-key="${free}text"]`)?.focus()); };
    const keep = attempt(async source => {
      const slot = ["r1", "r2", "r3", "r4"].find(k => !refs[k]); if (!slot) return toast("All four references are in use. Remove one first.");
      const s = now(), span = recorded() ? { from: s["time.offset"] - 6 * s["time.scale"], to: s["time.offset"] + 6 * s["time.scale"] } : {};
      const r = await api("refs/save", { ref: slot, source, recorded: recorded(), ...span }); S.work = r.work;
      const a = axis(source); S.extra[slot + ".scale"] = a.scale; S.extra[slot + ".offset"] = a.offset; if (recorded()) refreshRec(); paint(true); toast(`${nameOf(source)} is kept as ${nameOf(slot)}`);
    });
    const scale = id => frame().traces[id] && el("div.row", {}, el("button", { "data-key": id + "-", "aria-label": "Zoom in", onclick: () => step(id + ".scale", -1) }, "−"),
      el("span", { style: "align-self:center;text-align:center" }, si(axis(id).scale, frame().traces[id].unit + "/div")), el("button", { "data-key": id + "+", "aria-label": "Zoom out", onclick: () => step(id + ".scale", 1) }, "+"),
      el("button", { "data-key": id + "fit", onclick: () => { autoScale(id); paint(true); } }, "Fit"));
    return [Object.keys(all).sort().map(id => el("div.block", {}, el("div.sw", {}, el("span", {}, swatch(id), " " + nameOf(id)), quiet("Remove", () => { const rest = { ...all }; delete rest[id]; delete S.extra[id + ".scale"]; setWork({ maths: rest }); }, id + "del"),
        el("button", { role: "switch", "aria-checked": String(all[id].on), "aria-label": "Show " + nameOf(id), "data-key": id + "on", onclick: () => change(id, { on: !all[id].on }) })),
      el("div.row", {}, el("input", { value: all[id].text, "data-key": id + "text", "aria-label": "Formula of " + nameOf(id), spellcheck: false, onchange: e => { delete S.extra[id + ".scale"]; change(id, { text: e.target.value }); } }),
        el("input", { value: all[id].unit, placeholder: "unit", "data-key": id + "unit", "aria-label": "Unit of " + nameOf(id), style: "flex:0 0 62px", onchange: e => change(id, { unit: e.target.value.trim() }) })),
      frame().problems[id] ? el("div.note.warn", {}, frame().problems[id]) : scale(id))),
      el("div.f", {}, el("span.l", {}, "Add a formula"), el("div.seg.wrap", {}, S.hello.formulas.map(f => el("button", { "data-key": "f" + f.text, title: f.text, disabled: !free, onclick: () => add(f.text) }, f.label))),
        el("small", {}, "Combine signals with + − * / and brackets. 20m means 0.02 and 1k means 1000.")),
      el("div.f", {}, el("span.l", {}, "Keep a trace as reference"), el("div.seg", {}, traces.filter(id => id[0] !== "r").map(id => el("button.src", { "data-key": "keep" + id, onclick: () => keep(id) }, swatch(id), nameOf(id)))),
        el("small", {}, "References stay on screen to compare with, also after a restart.")),
      Object.entries(refs).map(([id, r]) => el("div.block", {}, el("div.sw", {}, el("span", {}, swatch(id), ` ${nameOf(id)}, from ${r.label}`),
        quiet("Remove", attempt(async () => { S.work = (await api("refs/delete", { ref: id })).work; delete S.extra[id + ".scale"]; if (recorded()) refreshRec(); paint(true); }), id + "del"),
        el("button", { role: "switch", "aria-checked": String(!!S.work.refs[id]), "aria-label": "Show " + nameOf(id), "data-key": id + "on", onclick: () => setWork({ refs: { ...S.work.refs, [id]: !S.work.refs[id] } }) })), scale(id)))];
  },
  decode() {
    const all = S.work.decoders, change = (i, patch) => setWork({ decoders: all.map((d, j) => i === j ? { ...d, ...patch } : d) });
    const add = kind => {
      const have = sources(), item = { kind, on: true };
      S.hello.decoders[kind].inputs.forEach((f, i) => { if (!f.optional || i < have.length && f.default) item[f.id] = have[i] || f.default; else item[f.id] = ""; });
      setWork({ decoders: [...all, item] });
    };
    return [all.length ? null : el("p.soft", {}, "A decoder reads the bytes from your signals and shows them below the traces."),
      el("div.f", {}, el("span.l", {}, "Add a decoder"), el("div.seg", {}, Object.entries(S.hello.decoders).map(([k, d]) => el("button", { "data-key": "add" + k, disabled: all.length > 3, onclick: () => add(k) }, d.name)))),
      all.map((d, i) => {
        const kind = S.hello.decoders[d.kind];
        return el("div.block", {}, el("div.sw", {}, el("span", {}, kind.name), quiet("Remove", () => setWork({ decoders: all.filter((_, j) => j !== i) }), i + "del"),
          el("button", { role: "switch", "aria-checked": String(d.on), "aria-label": "Show " + kind.name, "data-key": i + "on", onclick: () => change(i, { on: !d.on }) })),
          kind.inputs.map(f => pickSource(f.label, d[f.id], v => change(i, { [f.id]: v }), { none: f.optional && "None", key: i + f.id })),
          kind.params.map(f => f.options ? pickOne(f.label, d[f.id], f.options, v => change(i, { [f.id]: v }), f.hint)
            : el("div.f", {}, el("label", {}, f.label), el("input", { value: d[f.id] === null ? "" : si(d[f.id], f.unit, 7), placeholder: "automatic", "data-key": i + f.id, "aria-label": f.label, onchange: e => { const v = e.target.value.trim() ? parseSI(e.target.value) : null; if (v === null && e.target.value.trim()) return toast("Enter a number, for example 9600"); change(i, { [f.id]: v }); } }), el("small", {}, f.hint))));
      }), el("div.live")];
  },
};

/* The parts of the panels that change with every new screen. */
const LIVE = {
  measure(box) {
    if (!box || held && box.contains(held)) return;
    if (!S.work.measures.length) return box.replaceChildren();
    box.replaceChildren(...(frame().measures || []).map(m => el("div.meter", {}, el("div.sw", {}, el("span", {}, m.sources.map(swatch), " " + meterOf(m.name).label),
      el("button.quiet", { "aria-label": `Stop measuring ${meterOf(m.name).label}`, onclick: () => setWork({ measures: S.work.measures.filter(x => !(x.name === m.name && x.sources.join() === m.sources.join())) }) }, "Remove")),
      m.value === null ? el("small.soft", {}, m.why) : el("b", {}, si(m.value, m.unit, 4)),
      m.stats && el("small.soft", {}, `${si(m.stats.low, m.unit)} to ${si(m.stats.high, m.unit)}, mean ${si(m.stats.mean, m.unit, 4)}, σ ${si(m.stats.spread, m.unit, 2)}`), m.stats && spark(m.stats),
      m.stats && el("small.soft", {}, m.stats.step ? `One value per ${si(m.stats.step, "s")}` : `${m.stats.count} screens`))));
  },
  spectrum(box) {
    const s = frame().spectrum; if (!box) return;
    if (!s) return box.replaceChildren();
    if (s.problem) return box.replaceChildren(el("div.note.warn", {}, s.problem));
    box.replaceChildren(el("table", {}, el("tr", {}, el("th", {}, "Highest lines"), el("th.n", {}, "RMS")), s.peaks.map(([f, v]) => el("tr", {}, el("td", {}, si(f, "Hz", 5)), el("td.n", {}, si(v, s.unit)))),
      el("tr", {}, el("td", {}, "Constant part"), el("td.n", {}, si(s.mean, s.unit)))), el("small.soft", {}, `Up to ${si(s.top, "Hz")}. Lines closer than ${si(s.resolution, "Hz", 2)} run together${recorded() ? "." : ": read the memory for more detail."}`));
  },
  decode(box) {
    if (!box || held && box.contains(held)) return;
    const rows = [], open = box.scrollTop;
    (frame().decoders || []).forEach((d, i) => {
      if (d.problem) rows.push(el("div.note.warn", {}, d.problem));
      for (const lane of d.lanes) {
        rows.push(el("div.sw", {}, el("span", {}, lane.name), lane.total ? quiet("Save table", () => save(`decoded?index=${i}${recorded() ? "&recorded=1" : ""}`)) : null));
        if (!lane.total) rows.push(el("small.soft", {}, "Nothing recognised in this signal."));
        else rows.push(el("div.bytes", {}, lane.events.slice(0, 300).map(e => el("button.byte." + e.kind, { title: si(e.a, "s", 6), onclick: () => recorded() && goTo(e) }, e.text))),
          lane.visible > 300 || lane.total > lane.visible ? el("small.soft", {}, `${Math.min(300, lane.visible)} shown of ${lane.total}. Zoom or move to see others.`) : null);
      }
    });
    box.replaceChildren(...rows.filter(Boolean)); box.scrollTop = open;
  },
};

function spark(stats) {
  const v = stats.trend, w = 280, h = 30, size = stats.high - stats.low || 1, NS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(NS, "svg"), line = document.createElementNS(NS, "polyline");
  svg.setAttribute("viewBox", `0 0 ${w} ${h}`); svg.setAttribute("class", "spark"); svg.setAttribute("aria-hidden", "true"); svg.setAttribute("preserveAspectRatio", "none");
  line.setAttribute("points", v.map((y, i) => y === null ? null : `${(i / Math.max(1, v.length - 1) * w).toFixed(1)},${(h - 2 - (y - stats.low) / size * (h - 4)).toFixed(1)}`).filter(Boolean).join(" "));
  svg.append(line); return svg;
}

function paintStrip() {
  const rows = (frame().measures || []).filter(m => m.value !== null || S.work.measures.length), bits = [];
  let last = "";
  for (const m of rows) {
    const id = m.sources.join(" "); if (id !== last) bits.push(m.sources.map(s => el("span.tag", { style: "background:" + colour(s) }, nameOf(s))));
    last = id; bits.push(el("span", { title: m.why }, el("span.soft", {}, meterOf(m.name).label), el("b", {}, si(m.value, m.unit))));
  }
  const over = Object.entries(frame().traces).filter(([, t]) => t.clipped).map(([id]) => nameOf(id));
  if (over.length) bits.unshift(el("span.note.warn", { style: "padding:2px 10px" }, `${over.join(" and ")} off the screen range: choose a larger scale`));
  if (recorded() && S.rec?.info.clipped.length) bits.unshift(el("span.note.warn", { style: "padding:2px 10px" }, `${S.rec.info.clipped.map(nameOf).join(" and ")} went off the scope's range`));
  swap($("strip"), bits);
}

/* ---- decoded bytes below the traces ------------------------------------ */

function drawLanes(g, w, h) {
  const lanes = (frame().decoders || []).flatMap(d => d.lanes); if (!lanes.length) return;
  g.save(); g.textAlign = "center";
  lanes.forEach((lane, k) => {
    const y = h - 48 - (lanes.length - 1 - k) * 28, end = [];
    g.fillStyle = "rgba(143,169,174,.16)"; g.fillRect(0, y, w, 24);
    for (const e of lane.events) {
      const a = Xof(e.a), b = Xof(e.b); if (b < 0 || a > w) continue;
      if (e.kind === "mark") { g.fillStyle = css("--dim"); g.fillRect(a - 1, y, 2, 24); if (!(a - end[0] < 60)) { g.textAlign = "left"; end[0] = a; } continue; }
      g.fillStyle = { error: "#ff9583", address: "#9fd8f0" }[e.kind] || css("--glow");
      const size = Math.max(1.5, b - a - 1.5), tip = Math.min(5, size / 3);
      g.beginPath(); g.moveTo(a + tip, y + 2); g.lineTo(a + size - tip, y + 2); g.lineTo(a + size, y + 12); g.lineTo(a + size - tip, y + 22); g.lineTo(a + tip, y + 22); g.lineTo(a, y + 12); g.fill();
      if (size > g.measureText(e.text).width + 6) { g.fillStyle = "#10272e"; g.textAlign = "center"; g.fillText(e.text, (Math.max(a, 0) + Math.min(a + size, w)) / 2, y + 13); }
    }
  });
  g.restore();
}

/* ---- the spectrum ------------------------------------------------------ */

const specCanvas = $("spec");
let specMap = null, specHover = null, specDrag = null;
function drawSpectrum() {
  const cfg = S.work?.spectrum, s = frame().spectrum;
  $("specbox").hidden = !cfg?.on || S.view === "tests";
  if ($("specbox").hidden) return;
  const { g, w, h } = fit(specCanvas), left = 66, right = 14, top = 12, bottom = h - 24;
  if (!s || s.problem || !s.f.length) { specMap = null; g.fillStyle = css("--dim"); g.textAlign = "center"; return g.fillText(s?.problem || (S.rec?.calculating && recorded() ? "Calculating" : "Waiting for a signal"), w / 2, h / 2); }
  const db = cfg.db, val = v => db ? 20 * Math.log10(Math.max(v, 1e-12)) : v;
  let hi = val(Math.max(...s.v)), lo = 0;
  if (db) { hi = Math.ceil((hi + 3) / 10) * 10; const middle = [...s.v].sort((a, b) => a - b)[s.v.length >> 1]; lo = Math.max(hi - 140, Math.min(hi - 60, Math.floor((val(middle) - 8) / 10) * 10)); } else hi = hi * 1.12 || 1;
  const fa = S.band[0] ?? (cfg.log ? s.f[0] || 1 : 0), fb = S.band[1] ?? s.top, L = f => cfg.log ? Math.log10(Math.max(f, 1e-9)) : f;
  const X = f => left + (L(f) - L(fa)) / (L(fb) - L(fa)) * (w - left - right), Y = v => top + (hi - Math.max(v, lo)) / (hi - lo) * (bottom - top);
  const F = x => { const u = L(fa) + (x - left) / (w - left - right) * (L(fb) - L(fa)); return cfg.log ? 10 ** u : u; };
  specMap = { F, fa, fb, left, w: w - left - right };
  g.strokeStyle = css("--grid"); g.lineWidth = 1; g.fillStyle = css("--dim"); g.textAlign = "right";
  for (const v of ticks(lo, hi, 6)) { g.beginPath(); g.moveTo(left, Y(v)); g.lineTo(w - right, Y(v)); g.stroke(); g.fillText(db ? v + " dB" : si(v, s.unit), left - 7, Y(v)); }
  g.textAlign = "center";
  const marks = cfg.log && fb / fa > 30 ? Array.from({ length: 12 }, (_, i) => 10 ** (Math.ceil(Math.log10(fa)) + i)).filter(f => f <= fb) : ticks(fa, fb, Math.max(3, w / 120));
  for (const f of marks) { g.beginPath(); g.moveTo(X(f), top); g.lineTo(X(f), bottom); g.stroke(); g.fillText(si(f, "Hz", 4), Math.min(X(f), w - 30), h - 11); }
  g.save(); g.beginPath(); g.rect(left, 0, w - left - right, bottom); g.clip();
  g.strokeStyle = ink(cfg.source); g.lineWidth = 1.5; g.lineJoin = "round"; g.beginPath();
  s.f.forEach((f, i) => { if (!cfg.log || f > 0) g.lineTo(X(f), Y(val(s.v[i]))); }); g.stroke();
  const used = [];
  for (const [f, v] of s.peaks.slice(0, 6)) {
    const x = X(f), y = Y(val(v)); if (x < left || x > w - right || used.some(u => Math.abs(u - x) < 74)) continue; used.push(x);
    g.fillStyle = css("--glow"); g.beginPath(); g.moveTo(x, y - 3); g.lineTo(x - 4, y - 10); g.lineTo(x + 4, y - 10); g.fill();
    g.textAlign = x > w - 90 ? "right" : "left"; g.fillText(si(f, "Hz", 4), x + (x > w - 90 ? -7 : 7), Math.max(y - 6, 9));
  }
  if (specHover !== null && !specDrag && specHover > left) {
    const f = F(specHover), i = s.f.reduce((b, x, j) => Math.abs(X(x) - specHover) < Math.abs(X(s.f[b]) - specHover) ? j : b, 0), text = `${si(s.f[i], "Hz", 5)}   ${si(s.v[i], s.unit)}${db ? `   ${val(s.v[i]).toFixed(1)} dB` : ""}`;
    g.strokeStyle = css("--dim"); g.beginPath(); g.moveTo(X(f), top); g.lineTo(X(f), bottom); g.stroke();
    const tw = g.measureText(text).width + 18, x = Math.min(Math.max(specHover + 10, left), w - tw - right);
    g.fillStyle = css("--glow"); g.fillRect(x, top + 18, tw, 24); g.fillStyle = "#10272e"; g.textAlign = "left"; g.fillText(text, x + 9, top + 31);
  }
  g.restore();
}
function setBand(a, b) {
  const top = frame().spectrum?.top; if (!top) return;
  const low = S.work.spectrum.log ? frame().spectrum.resolution / 2 : 0;
  a = Math.max(low, a); b = Math.min(top, b);
  S.band = a <= low * 1.001 && b >= top * 0.999 || !(b > a) ? [null, null] : [a, b];
  if (recorded()) refreshRec(); drawSpectrum();
}
const specX = e => e.clientX - specCanvas.getBoundingClientRect().left;
specCanvas.addEventListener("wheel", e => {
  if (!specMap) return; e.preventDefault();
  const log = S.work.spectrum.log, L = log ? Math.log : x => x, E = log ? Math.exp : x => x, k = Math.exp(Math.max(-60, Math.min(60, e.deltaY || e.deltaX)) / 250), f = L(specMap.F(specX(e)));
  setBand(E(f + (L(specMap.fa) - f) * k), E(f + (L(specMap.fb) - f) * k));
}, { passive: false });
specCanvas.onpointerdown = e => { if (specMap) { specCanvas.setPointerCapture(e.pointerId); specDrag = { x: specX(e), ...specMap }; } };
specCanvas.onpointermove = e => {
  specHover = specX(e);
  if (specDrag) {
    const log = S.work.spectrum.log, L = log ? Math.log : x => x, E = log ? Math.exp : x => x, d = specDrag, move = (d.x - specHover) / d.w * (L(d.fb) - L(d.fa)), a = E(L(d.fa) + move), b = E(L(d.fb) + move);
    if (b <= frame().spectrum.top && a >= 0) return setBand(a, b);
  }
  drawSpectrum();
};
specCanvas.onpointerup = specCanvas.onpointercancel = () => { specDrag = null; };
specCanvas.onpointerleave = () => { specHover = null; drawSpectrum(); };
specCanvas.ondblclick = () => { S.band = [null, null]; if (recorded()) refreshRec(); drawSpectrum(); };

/* ---- the recording view ------------------------------------------------ */

function openRec(info) {
  const state = {}, span = info.to - info.from;
  for (const [id, c] of Object.entries(info.channels)) Object.assign(state, { [id + ".on"]: true, [id + ".scale"]: c.scale ?? undefined, [id + ".offset"]: c.offset ?? undefined });
  state["time.scale"] = span / 12; state["time.offset"] = (info.from + info.to) / 2;
  S.rec = { info, state, frame: null, cursors: null, whole: null };
  S.band = [null, null]; S.gated = false;
  if (S.sel === "trig" || S.sel === "acq" || S.sel === "disp") S.sel = "time";
  $("blank").replaceChildren(); refreshRec(); paint(true);
}
/* The traces come at once; the calculations follow when the view has come to rest. */
let recTurn = 0, recTimer, recBusy = false, recAgain = false;
function refreshRec() {
  clearTimeout(recTimer); recTimer = setTimeout(() => loadRec(false), 160);
  if (recBusy) recAgain = true; else loadRec(true);
}
async function loadRec(light) {
  const rec = S.rec; if (!rec) return;
  const s = rec.state, q = frameQuery(), turn = ++recTurn;
  q.set("from", s["time.offset"] - 6 * s["time.scale"]); q.set("to", s["time.offset"] + 6 * s["time.scale"]); q.set("bins", Math.round(dims.w * 1.2) || 1100);
  if (light) { q.set("light", 1); recBusy = true; } else rec.calculating = true;
  try {
    const f = await api("recording/frame?" + q);
    if (rec !== S.rec || turn < rec.newest) return;
    rec.newest = turn; rec.frame = light ? { ...rec.frame, ...f } : f;
    const ids = Object.keys(f.traces).join(); if (ids !== rec.ids) { rec.ids = ids; loadWhole(rec); }
  } catch (e) { toast(e.message); } finally {
    if (light) { recBusy = false; if (recAgain) { recAgain = false; loadRec(true); } } else rec.calculating = false;
  }
  if (recorded()) paint();
}
async function loadWhole(rec) {
  try { rec.whole = (await api("recording/frame?light=1&bins=700")).traces; } catch { return; }
  if (recorded()) paint();
}
function zoomRec(scale, offset) {
  const { info, state } = S.rec, all = (info.to - info.from) / 12;
  scale = Math.min(all, Math.max(scale, info.dt * 0.8));
  state["time.scale"] = scale; state["time.offset"] = Math.min(info.to - 6 * scale, Math.max(info.from + 6 * scale, offset));
  if (all - scale < 1e-9 * all) state["time.offset"] = (info.from + info.to) / 2;
  refreshRec(); paint();
}
/* A time without the digits that do not matter at this zoom. */
const tidy = (t, scale) => { const unit = 10 ** Math.floor(Math.log10(scale / 20)); return Number((Math.round(t / unit) * unit).toPrecision(9)); };
const showAll = () => zoomRec(Infinity, 0);
function goTo(e) { const s = S.rec.state; zoomRec(Math.min(s["time.scale"], Math.max((e.b - e.a) * 1.2, S.rec.info.dt * 20)), (e.a + e.b) / 2); }

const readMemory = attempt(async once => {
  if (!S.conn) return connectDialog();
  S.reader = (await api("recording/read", { once })).reader; show("rec");
  while (S.reader?.active) {
    await sleep(120);
    const r = await api("recording"); S.reader = r.reader; S.status = { waiting: "WAIT", reading: "STOP" }[r.reader.phase] || "STOP";
    if (recorded()) { blankRec(); paintTop(); }
    if (!r.reader.active && r.reader.phase === "done") openRec(r.info);
  }
  blankRec(); paint(true);
});
function blankRec() {
  const box = $("blank"), r = S.reader;
  if (r?.active) return box.replaceChildren(el("div.guide", { style: "display:grid" }, el("p.say", {}, r.phase === "waiting" ? "Waiting for the trigger" : "Reading the scope's memory"),
    r.phase === "waiting" ? el("p.soft", {}, "The scope records once, as soon as the signal passes the trigger level.") : el("progress", { value: r.progress }),
    el("div.acts", {}, r.phase === "waiting" && el("button.go", { onclick: attempt(() => api("action", { name: "force" })) }, "Record now"), el("button.alt", { onclick: attempt(() => api("recording/cancel", {})) }, "Cancel"))));
  if (S.rec && r?.phase !== "failed") return box.replaceChildren();
  box.replaceChildren(el("h2", {}, r?.phase === "failed" ? "The recording could not be read" : "No recording yet"), el("p", {}, r?.phase === "failed" ? r.error : "A recording holds every sample in the scope's memory, thousands of times more than the live screen shows. You can zoom, measure and decode it here, also without the scope."),
    el("div", {}, S.conn ? [el("button.go", { onclick: () => readMemory(false) }, "Read memory now"), el("button", { onclick: () => readMemory(true) }, "Record once")] : el("button.go", { onclick: connectDialog }, "Connect a scope"), el("button", { onclick: openFile }, "Open a recording"), S.rec && el("button", { onclick: () => { S.reader = null; blankRec(); } }, "Close")));
}

function paintRecDeck() {
  const rec = S.rec, box = $("deck"), old = box.querySelector("#overview"), busy = !!S.reader?.active;
  const buttons = el("div.runs", {}, el("button.big", { "data-key": "again", disabled: busy || !S.conn, title: "Read what is in the scope's memory now", onclick: () => readMemory(false) }, "Read memory"), el("button.big", { "data-key": "once", disabled: busy || !S.conn, title: "Wait for the trigger and record once", onclick: () => readMemory(true) }, "Record once"),
    el("button", { "data-key": "open", onclick: openFile }, "Open"), el("button", { "data-key": "save", disabled: !rec, onclick: () => save("recording/file") }, "Save"));
  const overview = old?.parentElement || el("div.over", {}, overviewCanvas()), ids = rec ? Object.keys(rec.info.channels) : [];
  const cards = ids.map(id => card(id, nameOf(id), shown(id + ".scale"), /^CH\d$/.test(rec.info.channels[id].label) ? "Offset " + shown(id + ".offset") : rec.info.channels[id].label, { mark: colour(id), foot: pair(id + ".scale") }));
  if (rec) cards.push(card("time", "Visible time", si(now()["time.scale"] * 12, "s"), "Around " + si(tidy(now()["time.offset"], now()["time.scale"]), "s", 5), { foot: pair("time.scale") }));
  box.style.gridTemplateColumns = `auto minmax(0,2.6fr) ${ids.length || rec ? `repeat(${cards.length},minmax(0,1fr))` : ""}`;
  swap(box, [buttons, overview, cards]);
  if (box.contains(overview)) drawOverview();
}
function overviewCanvas() {
  const c = el("canvas", { id: "overview", role: "img", "aria-label": "The whole recording; drag to move" });
  const move = e => { if (!S.rec) return; const b = c.getBoundingClientRect(), i = S.rec.info; zoomRec(S.rec.state["time.scale"], i.from + (e.clientX - b.left) / b.width * (i.to - i.from)); };
  c.onpointerdown = e => { c.setPointerCapture(e.pointerId); move(e); }; c.onpointermove = e => { if (e.buttons) move(e); };
  new ResizeObserver(() => S.view === "rec" && drawOverview()).observe(c);
  return c;
}
function drawOverview() {
  const c = $("overview"); if (!c) return;
  const { g, w, h } = fit(c), rec = S.rec; if (!rec?.whole) return;
  const { from, to } = rec.info, X = t => (t - from) / (to - from) * w, s = rec.state;
  for (const [id, t] of Object.entries(rec.whole)) {
    if (id[0] !== "c" || !t.lo.length) continue;
    const lo = Math.min(...t.lo), hi = Math.max(...(t.hi || t.lo)), size = hi - lo || 1; g.globalAlpha = 0.85;
    drawEnvelope(g, t, X, v => h - 5 - (v - lo) / size * (h - 10), ink(id), 1);
  }
  g.globalAlpha = 1;
  const a = X(s["time.offset"] - 6 * s["time.scale"]), b = X(s["time.offset"] + 6 * s["time.scale"]);
  g.fillStyle = "rgba(11,28,33,.62)"; g.fillRect(0, 0, a, h); g.fillRect(b, 0, w - b, h);
  g.strokeStyle = css("--glow"); g.lineWidth = 2; g.strokeRect(Math.max(1, a), 1, Math.max(4, Math.min(w - 1, b) - Math.max(1, a)), h - 2);
}
