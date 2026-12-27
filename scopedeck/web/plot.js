/* SPDX-License-Identifier: GPL-3.0-or-later */
"use strict";
/* Drawing helpers shared by the live screen and the result graphs. */

const css = name => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

function si(value, unit = "", digits = 3) {
  if (value === null || value === undefined || !isFinite(value)) return "–";
  const num = v => { const t = Number(v.toPrecision(digits)); return Math.abs(t) >= 10 ** digits ? t.toFixed(0) : String(t); };
  if (unit === "%" || unit.includes("²")) return num(value) + " " + unit;
  if (value === 0 || !unit) return num(value) + (unit ? " " + unit : "");
  for (const [f, p] of [[1e9, "G"], [1e6, "M"], [1e3, "k"], [1, ""], [1e-3, "m"], [1e-6, "µ"], [1e-9, "n"]])
    if (Math.abs(value) >= f * 0.9995 || f === 1e-9) return num(value / f) + " " + p + unit;
}

/* "20m", "1.5 kHz", "50 mA", "2e-3" and "0x5A" are all numbers. */
function parseSI(text) {
  if (/^\s*0x[0-9a-f]+\s*$/i.test(text)) return parseInt(text, 16);
  const m = /^\s*([-+]?(?:\d+[.,]?\d*|[.,]\d+)(?:e[-+]?\d+)?)\s*([GMkmuµn]?)/i.exec(text);
  if (!m) return null;
  const f = { G: 1e9, M: 1e6, k: 1e3, K: 1e3, m: 1e-3, u: 1e-6, "µ": 1e-6, n: 1e-9 }[m[2]] || 1;
  return Number((parseFloat(m[1].replace(",", ".")) * f).toPrecision(9));
}

function ticks(low, high, count) {
  if (!(high > low)) return [low];
  const raw = (high - low) / count, mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 5, 10].map(m => m * mag).find(s => s >= raw * 0.999);
  const out = [];
  for (let i = Math.ceil(low / step - 1e-9); i * step <= high + step * 1e-6; i++) out.push(Number((i * step).toPrecision(10)));
  return out;
}

function fit(canvas) {
  const box = canvas.getBoundingClientRect(), dpr = window.devicePixelRatio || 1;
  const w = Math.max(1, Math.round(box.width * dpr)), h = Math.max(1, Math.round(box.height * dpr));
  if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
  const g = canvas.getContext("2d");
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, box.width, box.height);
  g.font = "500 13px Barlow, system-ui, sans-serif";
  g.textBaseline = "middle";
  return { g, w: box.width, h: box.height };
}

/* A line, or a band from lowest to highest when there are more samples than pixels. */
function drawEnvelope(g, d, X, Y, colour, width, dash) {
  g.strokeStyle = g.fillStyle = colour; g.lineWidth = width; g.lineJoin = "round"; g.beginPath();
  if (d.hi) {
    d.hi.forEach((v, j) => g.lineTo(X(d.t0 + j * d.dt), Y(v)));
    for (let j = d.lo.length - 1; j >= 0; j--) g.lineTo(X(d.t0 + j * d.dt), Y(d.lo[j]));
    g.closePath(); g.fill();
  } else {
    if (dash) g.setLineDash(dash);
    d.lo.forEach((v, j) => g.lineTo(X(d.t0 + j * d.dt), Y(v)));
  }
  g.stroke(); g.setLineDash([]);
  if (!d.hi && d.lo.length && X(d.t0 + d.dt) - X(d.t0) > 9) d.lo.forEach((v, j) => { g.beginPath(); g.arc(X(d.t0 + j * d.dt), Y(v), 2.4, 0, 7); g.fill(); });
}

/* One graph of a test result. `zoom` is shared, so all graphs of a result move together. */
class Graph {
  constructor(box, plot, load, zoom, onZoom) {
    Object.assign(this, { plot, load, zoom, onZoom, data: [], hover: null, drag: null, turn: 0 });
    this.canvas = box.appendChild(document.createElement("canvas"));
    this.canvas.setAttribute("role", "img");
    this.canvas.setAttribute("aria-label", plot.title);
    this.colours = ["--c1", "--c2", "--c3"];
    const at = e => e.clientX - this.canvas.getBoundingClientRect().left;
    this.canvas.onpointerdown = e => { this.canvas.setPointerCapture(e.pointerId); this.drag = [at(e), at(e)]; };
    this.canvas.onpointermove = e => { this.hover = at(e); if (this.drag) this.drag[1] = at(e); this.draw(); };
    this.canvas.onpointerleave = () => { this.hover = null; this.draw(); };
    this.canvas.onpointerup = () => {
      const d = this.drag; this.drag = null;
      if (d && Math.abs(d[1] - d[0]) > 8) {
        const [a, b] = d.map(x => this.time(x)).sort((x, y) => x - y);
        if (b - a > 1e-8) this.onZoom(a, b);
      }
      this.draw();
    };
    this.canvas.ondblclick = () => this.onZoom(null, null);
    new ResizeObserver(() => this.draw()).observe(box);
  }
  time(x) { return this.a + (x - this.left) / (this.w - this.left - 12) * (this.b - this.a); }
  async refresh() {
    const turn = ++this.turn, names = [...(this.plot.behind ? [this.plot.behind] : []), ...this.plot.show];
    const data = await Promise.all(names.map(n => this.load(n, this.zoom.a, this.zoom.b)));
    if (turn === this.turn) { this.data = data; this.draw(); }
  }
  draw() {
    const { g, w, h } = fit(this.canvas), p = this.plot, bottom = h - 26, top = 10;
    this.w = w; this.left = 70; this.a = this.zoom.a; this.b = this.zoom.b;
    if (!this.data.length || !(this.b > this.a)) return;
    let low = Infinity, high = -Infinity;
    for (const d of this.data) for (const s of [d.lo, d.hi]) if (s) for (const v of s) { if (v < low) low = v; if (v > high) high = v; }
    for (const l of p.lines) { low = Math.min(low, l.at); high = Math.max(high, l.at); }
    if (!isFinite(low)) return;
    const pad = (high - low) * 0.07 || Math.abs(high) || 1; low -= pad; high += pad;
    const X = t => this.left + (t - this.a) / (this.b - this.a) * (w - this.left - 12);
    const Y = v => top + (high - v) / (high - low) * (bottom - top);
    g.lineWidth = 1; g.strokeStyle = css("--grid"); g.fillStyle = css("--dim");
    g.textAlign = "right";
    for (const v of ticks(low, high, 5)) { g.beginPath(); g.moveTo(this.left, Y(v)); g.lineTo(w - 12, Y(v)); g.stroke(); g.fillText(si(v, p.unit), this.left - 8, Y(v)); }
    g.textAlign = "center";
    for (const t of ticks(this.a, this.b, Math.max(3, w / 110))) { g.beginPath(); g.moveTo(X(t), top); g.lineTo(X(t), bottom); g.stroke(); g.fillText(si(t, "s"), Math.min(X(t), w - 28), h - 12); }
    g.save(); g.beginPath(); g.rect(this.left, 0, w - this.left - 12, bottom); g.clip();
    this.data.forEach((d, i) => {
      const k = i - (p.behind ? 1 : 0);
      drawEnvelope(g, d, X, Y, k < 0 ? "#4a6a72" : css(this.colours[k % 3]), k < 0 ? 1 : 1.7);
    });
    g.setLineDash([7, 5]); g.lineWidth = 1.3; g.textAlign = "right"; g.strokeStyle = g.fillStyle = "#ff9583";
    for (const l of p.lines) { g.beginPath(); g.moveTo(this.left, Y(l.at)); g.lineTo(w, Y(l.at)); g.stroke(); g.fillText(l.label, w - 20, Y(l.at) - 9); }
    g.setLineDash([]);
    if (this.drag) { g.fillStyle = "rgba(220,235,236,.18)"; g.fillRect(this.drag[0], top, this.drag[1] - this.drag[0], bottom - top); }
    else if (this.hover !== null && this.hover > this.left) {
      const t = this.time(this.hover);
      g.strokeStyle = css("--dim"); g.lineWidth = 1; g.beginPath(); g.moveTo(this.hover, top); g.lineTo(this.hover, bottom); g.stroke();
      const parts = [si(t, "s", 4)];
      this.data.slice(p.behind ? 1 : 0).forEach((d, i) => {
        const j = Math.round((t - d.t0) / d.dt);
        if (j < 0 || j >= d.lo.length) return;
        const v = d.hi && Math.abs(d.hi[j]) > Math.abs(d.lo[j]) ? d.hi[j] : d.lo[j];
        parts.push((p.show.length > 1 ? p.names[i] + " " : "") + si(v, p.unit));
      });
      const text = parts.join("   "), tw = g.measureText(text).width + 18, x = Math.min(Math.max(this.hover + 10, this.left), w - tw - 14);
      g.fillStyle = css("--glow"); g.fillRect(x, top + 2, tw, 24); g.fillStyle = "#10272e"; g.textAlign = "left"; g.fillText(text, x + 9, top + 15);
    }
    g.restore();
  }
}
