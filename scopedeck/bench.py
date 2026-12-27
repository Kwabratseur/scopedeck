# SPDX-License-Identifier: GPL-3.0-or-later
"""Everything the scope and recording views show: traces, maths, references, measurements, spectrum, decoders.

A live screen and a recording both arrive here as signals, so every function works on both.
"""

import csv
import io
import json
import threading
from collections import deque
from dataclasses import replace

import numpy as np

from . import decode, dsp, maths, meters, paths, spectrum
from .dsp import AnalysisError, Signal

MATHS, REFS = ("m1", "m2", "m3", "m4"), ("r1", "r2", "r3", "r4")
DEFAULT_METERS = ("peak_to_peak", "highest", "lowest", "mean", "rms", "frequency")
MOST_ROWS = 1_000_000
REF_POINTS = 500_000


def short(values):
    """Six digits are plenty for a screen and make the messages much smaller."""
    return None if values is None else [None if v is None else float(f"{v:.6g}") for v in values]


def clean(work):
    """The user's choices, with everything unknown refused. Raises ValueError with a usable message."""
    work = work if isinstance(work, dict) else {}
    out = {"maths": {}, "refs": {}, "measures": [], "decoders": []}
    for key, item in (work.get("maths") or {}).items():
        if key not in MATHS:
            raise ValueError("Unknown maths channel.")
        text = str(item.get("text", "")).strip()
        _, used = maths.parse(text)
        if any(u[0] == "m" and u >= key for u in used):
            raise ValueError(f"{key.upper()} can only use maths channels before it.")
        out["maths"][key] = {"text": text, "on": bool(item.get("on", True)), "unit": str(item.get("unit") or "")[:8]}
    for key, on in (work.get("refs") or {}).items():
        if key in REFS:
            out["refs"][key] = bool(on)
    for item in (work.get("measures") or [])[:24]:
        name, sources = item["name"], list(item["sources"])
        if name not in meters.METERS or len(sources) != meters.METERS[name]["signals"] \
                or any(s not in decode.SOURCES for s in sources):
            raise ValueError("Unknown measurement or signal.")
        entry = {"name": name, "sources": sources}
        if entry not in out["measures"]:
            out["measures"].append(entry)
    spec = {"on": False, "source": "ch1", "window": "hann", "db": True, "log": False, "average": 1, **(work.get("spectrum") or {})}
    if spec["source"] not in decode.SOURCES or spec["window"] not in spectrum.WINDOWS:
        raise ValueError("Unknown signal or window for the spectrum.")
    out["spectrum"] = {"on": bool(spec["on"]), "source": spec["source"], "window": spec["window"], "db": bool(spec["db"]),
                       "log": bool(spec["log"]), "average": min(max(int(spec["average"]), 1), 256)}
    for item in (work.get("decoders") or [])[:4]:
        out["decoders"].append({**decode.clean(item), "on": bool(item.get("on", True))})
    return out


class Recording:
    """A capture in the units of its probes."""

    def __init__(self, capture, channels, title):
        self.capture, self.title, self.channels, self.signals = capture, str(title)[:120], {}, {}
        if not (np.isfinite(capture.t0) and np.isfinite(capture.dt) and capture.dt > 0):
            raise ValueError("This recording has no usable time axis.")
        for key, trace in capture.traces.items():
            item = channels.get(key, {})
            if key not in decode.SOURCES[:4] or trace.codes.ndim != 1 or not trace.codes.size:
                raise ValueError("This recording has channels that ScopeDeck does not know.")
            factor, unit = float(item.get("factor", 1)), str(item.get("unit", "V"))[:8]
            number = lambda name, item=item: float(item[name]) if item.get(name) is not None else None
            self.channels[key] = {"factor": factor, "unit": unit, "label": str(item.get("label", key.upper()))[:80],
                                  "scale": number("scale"), "offset": number("offset")}
            self.signals[key] = Signal(capture.t0, capture.dt, trace.volts() * factor, unit, step=abs(trace.gain * factor))
        if not self.signals:
            raise ValueError("This recording is empty.")
        self.maths, self.lanes = {}, {}  # results are kept: a formula over 24 million points takes a while

    def info(self):
        first = next(iter(self.signals.values()))
        return {"title": self.title, "from": first.t0, "to": first.t1, "points": self.capture.points, "dt": self.capture.dt,
                "channels": self.channels, "scope": self.capture.meta,
                "clipped": [k for k, t in self.capture.traces.items() if t.clipped > 0]}


class Statistics:
    def __init__(self):
        self.count, self.low, self.high, self.total, self.squares = 0, np.inf, -np.inf, 0.0, 0.0
        self.trend = deque(maxlen=200)

    def add(self, value):
        self.trend.append(value)
        if value is not None:
            self.count, self.low, self.high = self.count + 1, min(self.low, value), max(self.high, value)
            self.total, self.squares = self.total + value, self.squares + value * value

    def view(self, step=None):
        if not self.count:
            return None
        mean = self.total / self.count
        return {"count": self.count, "low": self.low, "high": self.high, "mean": mean, "step": step,
                "spread": max(0.0, self.squares / self.count - mean ** 2) ** 0.5, "trend": short(self.trend)}


class Bench:
    def __init__(self, work=None):
        self.lock = threading.RLock()
        try:
            self.work = clean(work)
        except (ValueError, KeyError, TypeError, AttributeError):  # settings from another version
            self.work = clean({})
        self.refs, self.ref_labels = {}, {}
        self._load_refs()
        self.live, self.clipped, self.recording = {}, [], None
        self.statistics, self._codes, self._average = {}, None, None

    def set_work(self, work):
        with self.lock:
            self.work = clean(work)
            wanted = {self._name(m) for m in self.work["measures"]}
            self.statistics = {k: v for k, v in self.statistics.items() if k in wanted}
            if self.recording:
                self.recording.maths, self.recording.lanes = {}, {}
            return self.work

    def reset(self):
        with self.lock:
            self.statistics, self._average = {}, None

    @staticmethod
    def _name(item):
        return (item["name"], *item["sources"])

    # -- references ---------------------------------------------------------------

    def _load_refs(self):
        for key in REFS:
            try:
                with np.load(paths.user_sub("references") / f"{key}.npz", allow_pickle=False) as data:
                    head = json.loads(str(data["header"]))
                    self.refs[key] = Signal(float(head["t0"]), float(head["dt"]), data["y"].astype(float), str(head["unit"]))
                    self.ref_labels[key] = str(head["label"])
            except (OSError, ValueError, KeyError):
                continue

    def save_ref(self, key, source, recorded, start=None, stop=None):
        with self.lock:
            signals, _ = self.signals(recorded)
            if key not in REFS or source not in signals:
                raise ValueError("Choose a visible trace to keep as a reference.")
            sig = signals[source].cut(start, stop)
            k = int(np.ceil(sig.y.size / REF_POINTS))
            y = sig.y if k == 1 else sig.y[: sig.y.size // k * k].reshape(-1, k).mean(axis=1)
            sig = Signal(sig.t0 + (k - 1) / 2 * sig.dt, sig.dt * k, y.astype(np.float32).astype(float), sig.unit)
            label = self.work["maths"][source]["text"] if source in self.work["maths"] else source.upper()
            np.savez_compressed(paths.user_sub("references") / f"{key}.npz", y=sig.y.astype(np.float32), header=np.array(
                json.dumps({"t0": sig.t0, "dt": sig.dt, "unit": sig.unit, "label": label})))
            self.refs[key], self.ref_labels[key] = sig, label
            self.work["refs"][key] = True
            self._forget()

    def delete_ref(self, key):
        with self.lock:
            if key in REFS:
                (paths.user_sub("references") / f"{key}.npz").unlink(missing_ok=True)
                for part in (self.refs, self.ref_labels, self.work["refs"]):
                    part.pop(key, None)
                self._forget()

    def _forget(self):
        if self.recording:
            self.recording.maths, self.recording.lanes = {}, {}

    def ref_view(self):
        return {k: {"label": self.ref_labels.get(k, ""), "unit": s.unit, "on": self.work["refs"].get(k, False)} for k, s in list(self.refs.items())}

    # -- signals --------------------------------------------------------------------

    def set_live(self, traces, state):
        """traces: channel number -> Capture of the screen. Returns whether this is a new screen."""
        with self.lock:
            codes = {n: cap.traces[f"ch{n}"].codes.tobytes() for n, cap in traces.items()}
            fresh, self._codes = codes != self._codes, codes
            self.live, self.clipped = {}, []
            for n, cap in traces.items():
                key = f"ch{n}"
                trace, ratio = cap.traces[key], state.get(f"{key}.ratio", 1)
                unit = {"VOLT": "V", "AMP": "A", "WATT": "W"}.get(state.get(f"{key}.unit"), "")
                if trace.codes.size:
                    self.live[key] = Signal(cap.t0, cap.dt, trace.volts() * ratio, unit, step=trace.gain * ratio)
                    if trace.clipped:
                        self.clipped.append(key)
            return fresh

    def signals(self, recorded):
        """(every signal by name, why a maths channel has no result)."""
        rec = self.recording if recorded else None
        if recorded and not rec:
            raise ValueError("There is no recording yet.")
        base = dict(rec.signals if rec else self.live)
        base.update(self.refs)
        problems = {}
        for key, item in sorted(self.work["maths"].items()):
            if rec and key in rec.maths:
                result = rec.maths[key]
            else:
                try:
                    result = maths.evaluate(maths.parse(item["text"])[0], base)
                    if item["unit"]:
                        result = replace(result, unit=item["unit"])
                except (AnalysisError, ValueError) as exc:
                    result = str(exc)
                if rec:
                    rec.maths[key] = result
            if isinstance(result, str):
                problems[key] = result
            else:
                base[key] = result
        return base, problems

    def shown(self, signals):
        return [k for k in signals if k[0] == "c" or k[0] == "m" and self.work["maths"][k]["on"]
                or k[0] == "r" and self.work["refs"].get(k)]

    # -- what a view draws -------------------------------------------------------------

    def frame(self, recorded, window=None, gate=None, selected="ch1", bins=1100, light=False, fresh=True, band=(None, None)):
        """window and gate are (from, to) in seconds. light leaves out everything but the traces."""
        with self.lock:
            signals, problems = self.signals(recorded)
            shown = self.shown(signals)
        # From here on without the lock, so a long calculation does not hold up scrolling.
        a, b = window or (None, None)
        bins = min(max(int(bins), 100), 4000)
        out = {"traces": {}, "problems": problems, "refs": self.ref_view()}
        for key in shown:
            env = dsp.envelope(signals[key], a, b, bins)
            out["traces"][key] = {"t0": env["t0"], "dt": env["dt"], "lo": short(env["lo"]), "hi": short(env["hi"]),
                                  "unit": signals[key].unit, "clipped": not recorded and key in self.clipped}
        if not light:
            part = gate or window
            out["measures"] = self._measure(signals, recorded, part, selected, fresh)
            out["spectrum"] = self._spectrum(signals, recorded, part, bins, fresh, band)
            out["decoders"] = self._decode(signals, recorded, window)
        return out

    def _measure(self, signals, recorded, part, selected, fresh):
        picked = self.work["measures"]
        chosen = picked or [{"name": n, "sources": [selected]} for n in DEFAULT_METERS]
        shapes, out = {}, []
        for item in chosen:
            name, sources = item["name"], item["sources"]
            row = {"name": name, "sources": sources, "value": None, "why": "", "unit": "", "stats": None}
            out.append(row)
            try:
                for s in sources:
                    if s not in signals:
                        raise AnalysisError(f"{s.upper()} is not shown.")
                    if s not in shapes:
                        shapes[s] = meters.Shape(signals[s].cut(*part) if part else signals[s])
            except AnalysisError as exc:
                row["why"] = str(exc)
                continue
            row["unit"] = meters.unit_of(name, signals[sources[0]])
            row["value"], row["why"] = meters.read(name, *(shapes[s] for s in sources))
            if not picked:
                continue
            if recorded:
                found = meters.trend(name, [shapes[s].sig for s in sources])
                if found:
                    stats = Statistics()
                    for v in found[2]:
                        stats.add(v)
                    row["stats"] = stats.view(found[1])
            else:
                stats = self.statistics.setdefault(self._name(item), Statistics())
                if fresh:
                    stats.add(row["value"])
                row["stats"] = stats.view()
        return out

    def _spectrum(self, signals, recorded, part, bins, fresh, band):
        cfg = self.work["spectrum"]
        if not cfg["on"]:
            return None
        try:
            if cfg["source"] not in signals:
                raise AnalysisError(f"{cfg['source'].upper()} is not shown.")
            sig = signals[cfg["source"]]
            sig = sig.cut(*part) if part else sig
            # Averaging splits a recording in parts; on the live screen it follows the last screens.
            segment = max(1024, 2 * sig.y.size // (cfg["average"] + 1)) if recorded else sig.y.size
            df, p, width = spectrum.power(sig, cfg["window"], min(segment, spectrum.SEGMENT))
            if not recorded and cfg["average"] > 1:
                key = (cfg["source"], cfg["window"], p.size, df)
                if self._average and self._average[0] == key:
                    old, count = self._average[1:]
                    count = min(count + fresh, cfg["average"])
                    p = old + (p - old) / count if fresh else old
                else:
                    count = 1
                self._average = (key, p, count)
            f, v = spectrum.columns(df, p, *band, bins=bins, log=cfg["log"])
            return {"f": short(f), "v": short(v), "unit": sig.unit, "peaks": spectrum.peaks(df, p), "top": (p.size - 1) * df,
                    "resolution": width, "mean": float(np.sqrt(p[0]))}
        except AnalysisError as exc:
            return {"problem": str(exc)}

    def lanes(self, item, signals, recorded):
        key = json.dumps(item, sort_keys=True)
        keep = self.recording.lanes if recorded else {}
        if key not in keep:
            keep[key] = decode.run(item, signals)
        return keep[key]

    def _decode(self, signals, recorded, window, most=1500):
        out = []
        for item in self.work["decoders"]:
            row = {"lanes": [], "problem": ""}
            out.append(row)
            if not item["on"]:
                continue
            try:
                for name, events in self.lanes(item, signals, recorded):
                    seen = [e for e in events if not window or e["b"] >= window[0] and e["a"] <= window[1]]
                    row["lanes"].append({"name": name, "total": len(events), "visible": len(seen), "events": seen[:most]})
            except AnalysisError as exc:
                row["problem"] = str(exc)
        return out

    # -- tables ----------------------------------------------------------------------

    def table(self, recorded, window=None):
        with self.lock:
            signals, _ = self.signals(recorded)
            parts = {k: signals[k].cut(*window) if window else signals[k] for k in self.shown(signals) if k[0] != "r"}
        if not parts:
            raise ValueError("There is no visible trace to save.")
        base = max(parts.values(), key=lambda s: s.y.size)
        if base.y.size > MOST_ROWS:
            raise ValueError(f"This part has {base.y.size / 1e6:.1f} million points. Zoom in to at most one million, "
                             "or save the recording itself.")
        t = base.t0 + np.arange(base.y.size) * base.dt
        columns = [np.char.mod("%.9g", t)]
        for s in parts.values():
            same = s.y.size == base.y.size and s.dt == base.dt and s.t0 == base.t0
            y = s.y if same else np.interp(t, s.t0 + np.arange(s.y.size) * s.dt, s.y, left=np.nan, right=np.nan)
            columns.append(np.char.mod("%.6g", y))
        out = io.StringIO()
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(["time (s)", *(f"{k.upper()} ({s.unit})" if s.unit else k.upper() for k, s in parts.items())])
        writer.writerows(zip(*columns))
        return out.getvalue()

    def decoded_table(self, recorded, index):
        with self.lock:
            signals, _ = self.signals(recorded)
            found = self.lanes(self.work["decoders"][index], signals, recorded)
        out = io.StringIO()
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(["lane", "from (s)", "to (s)", "kind", "value", "text"])
        for name, events in found:
            writer.writerows([name, f"{e['a']:.9g}", f"{e['b']:.9g}", e["kind"], "" if e["value"] is None else e["value"], e["text"]]
                             for e in events)
        return out.getvalue()
