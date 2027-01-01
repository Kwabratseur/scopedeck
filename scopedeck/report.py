# SPDX-License-Identifier: GPL-3.0-or-later
"""A printable, self-contained report of one test run."""

import html
import time

import numpy as np

from . import APP_NAME, __version__, dsp, sequence

WORDS = {"pass": "Passed", "info": "Measured", "warn": "Attention", "fail": "Failed"}
INK = {"pass": "#1b6e3c", "info": "#17404f", "warn": "#8a5a00", "fail": "#a32a1c"}
SERIES = ["#0b5c7a", "#b0472e", "#5a7d1f"]


def ticks(low, high, count=5):
    if not high > low:
        high = low + 1
    raw = (high - low) / count
    mag = 10 ** np.floor(np.log10(raw))
    step = next(m * mag for m in (1, 2, 5, 10) if m * mag >= raw * 0.999)
    first = np.ceil(low / step) * step
    return [float(first + i * step) for i in range(int((high - first) / step + 1e-6) + 1)]


def plot_svg(plot, signals, width=900, height=250):
    left, right, top, bottom = 74, 14, 10, 34
    main = [(dsp.envelope(signals[n], bins=600), SERIES[i % 3], plot["names"][i])
            for i, n in enumerate(plot["show"])]
    if plot["behind"]:
        main.insert(0, (dsp.envelope(signals[plot["behind"]], bins=600), "#c3cccb", None))
    values = [v for env, _, _ in main for part in (env["lo"], env["hi"]) if part for v in part]
    values += [line["at"] for line in plot["lines"]] or [0]
    low, high = min(values), max(values)
    pad = (high - low) * 0.06 or 1
    low, high = low - pad, high + pad
    t0 = min(env["t0"] for env, _, _ in main)
    t1 = max(env["t0"] + env["dt"] * len(env["lo"]) for env, _, _ in main)
    fx = lambda t: left + (t - t0) / (t1 - t0) * (width - left - right)
    fy = lambda v: top + (high - v) / (high - low) * (height - top - bottom)
    out = [f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="{html.escape(plot["title"])}">']
    for v in ticks(low, high):
        out.append(f'<path d="M{left} {fy(v):.1f}H{width - right}" stroke="#dfe5e4"/>'
                   f'<text x="{left - 8}" y="{fy(v) + 4:.1f}" text-anchor="end">{html.escape(sequence.fmt(round(v, 12), plot["unit"]))}</text>')
    for t in ticks(t0, t1, 8):
        out.append(f'<text x="{min(fx(t), width - 24):.1f}" y="{height - 12}" text-anchor="middle">'
                   f'{html.escape(sequence.fmt(round(t, 12), "s"))}</text>')
    for env, colour, _ in main:
        xs = [fx(env["t0"] + i * env["dt"]) for i in range(len(env["lo"]))]
        if env["hi"]:
            pts = [f"{x:.1f},{fy(v):.1f}" for x, v in zip(xs, env["hi"])]
            pts += [f"{x:.1f},{fy(v):.1f}" for x, v in zip(reversed(xs), reversed(env["lo"]))]
            out.append(f'<polygon points="{" ".join(pts)}" fill="{colour}" stroke="{colour}" stroke-width=".7"/>')
        else:
            pts = " ".join(f"{x:.1f},{fy(v):.1f}" for x, v in zip(xs, env["lo"]))
            out.append(f'<polyline points="{pts}" fill="none" stroke="{colour}" stroke-width="1.5"/>')
    for line in plot["lines"]:
        y = fy(line["at"])
        out.append(f'<path d="M{left} {y:.1f}H{width - right}" stroke="#a32a1c" stroke-dasharray="6 4"/>'
                   f'<text x="{width - right - 4}" y="{y - 5:.1f}" text-anchor="end" fill="#a32a1c">{html.escape(line["label"])}</text>')
    out.append("</svg>")
    names = [(c, n) for _, c, n in main if n]
    legend = "" if len(names) < 2 else '<p class="legend">' + " ".join(
        f'<span><i style="background:{c}"></i>{html.escape(n)}</span>' for c, n in names) + "</p>"
    return "".join(out) + legend


def build(run) -> str:
    e, seq, res = html.escape, run.seq, run.result
    meta = next(iter(run.captures.values())).meta
    rows = "".join(
        f"<tr><td>{e(r['label'])}</td><td class=n>{e(r['text'])}</td>"
        f"<td class=n>{'± ' + e(r['spread_text']) if r['spread_text'] else ''}</td></tr>" for r in res["results"])
    setup = "".join(f"<tr><td>{e(seq['params'][k]['label'])}</td><td>"
                    f"{e(v if isinstance(v, str) else sequence.fmt(v, seq['params'][k].get('unit', '')))}</td></tr>"
                    for k, v in run.params.items())
    for name, w in run.wiring.items():
        p = run.probes[w["probe"]]
        cal = f", calibrated {p['calibration']['date']} (×{p['calibration']['gain']:.4f})" if p.get("calibration") else ""
        setup += f"<tr><td>{e(seq['inputs'][name]['label'])}</td><td>CH{w['channel']}, {e(p['name'] + cal)}</td></tr>"
    setup += f"<tr><td>Oscilloscope</td><td>{e(meta['model'])}, serial {e(meta['serial'])}, firmware {e(meta['firmware'])}</td></tr>"
    verdict = "".join(f'<li style="color:{INK[v["status"]]}">{e(v["text"])}</li>' for v in res["verdict"])
    notes = "".join(f"<li>{e(w)}</li>" for w in res["warnings"])
    plots = "".join(f"<h2>{e(p['title'])}</h2>{plot_svg(p, res['signals'])}" for p in res["plots"])
    decoded = "".join(
        f"<h2>{e(d['label'])}</h2>" + "".join(
            f"<p class=s>{e(lane['name'])}, {lane['total']} in total</p><p class=b>"
            + "".join(f"<span>{e(x['text'])}</span>" for x in lane["events"]) + "</p>" for lane in d["lanes"])
        for d in res["decoded"] if d["lanes"])
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(run.started))
    return f"""<!doctype html><html lang="en"><meta charset="utf-8"><title>{e(seq['name'])}, {when}</title>
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{font:16px/1.5 system-ui,sans-serif;color:#17252b;max-width:900px;margin:32px auto;padding:0 20px}}
h1{{margin:0;font-size:28px;line-height:1.2}}h2{{font-size:18px;margin:28px 0 6px}}ul{{padding-left:20px;margin:8px 0}}
.o{{font-size:20px;font-weight:600;color:{INK[res['overall']]};margin:18px 0 0}}table{{border-collapse:collapse;width:100%}}
td{{border-bottom:1px solid #dfe5e4;padding:5px 12px 5px 0}}.n{{text-align:right;font-variant-numeric:tabular-nums}}
svg{{width:100%;height:auto;font-size:12px;fill:#55666c}}svg polyline{{fill:none}}.legend span{{margin-right:18px;font-size:14px}}
.legend i{{display:inline-block;width:18px;height:4px;margin-right:6px;vertical-align:middle}}.s{{color:#55666c;font-size:14px}}
.b span{{display:inline-block;background:#eef3f2;border-radius:3px;padding:0 6px;margin:0 3px 3px 0}}
@media print{{body{{margin:0}}h2,svg,table{{break-inside:avoid}}}}</style>
<h1>{e(seq['name'])}</h1><p class="s">{when}</p>
<p class="o">{WORDS[res['overall']]}</p><ul>{verdict}</ul>
{'<h2>Check these first</h2><ul>' + notes + '</ul>' if notes else ''}
<h2>Results</h2><table>{rows}</table>{decoded}{plots}<h2>Setup</h2><table>{setup}</table>
<p class="s">± adds the data sheet errors of the probe and the scope. It is not a calibration certificate.
Made with {APP_NAME} {__version__}.</p></html>"""
