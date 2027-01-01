# SPDX-License-Identifier: GPL-3.0-or-later
"""Runs a test sequence on a scope: set up, guide the user, record, evaluate."""

import math
import threading
import time

from . import probes, sequence
from .dsp import AnalysisError
from .link import LinkError


def check_wiring(seq, wiring, probe_list):
    wiring = wiring or {}
    out, used = {}, {}
    for name, item in seq["inputs"].items():
        given = {k: v for k, v in (wiring.get(name) or {}).items() if v not in (None, "")}
        channel, probe_id = int(given.get("channel", item["channel"])), given.get("probe", item["probe"])
        if channel not in (1, 2, 3, 4):
            raise ValueError(f"{item['label']}: choose channel 1 to 4")
        if channel in used:
            raise ValueError(f"{item['label']} and {used[channel]} cannot share channel {channel}")
        if probe_id not in probe_list:
            raise ValueError(f"{item['label']}: unknown probe {probe_id!r}")
        if probe_list[probe_id]["quantity"] != item["quantity"]:
            raise ValueError(f"{item['label']} needs a {item['quantity']} probe, "
                             f"but {probe_list[probe_id]['name']} measures {probe_list[probe_id]['quantity']}")
        used[channel] = item["label"]
        out[name] = {"channel": channel, "probe": probe_id}
    return out


def configure(scope, seq, step, params, wiring, probe_list):
    """Put the scope in the state one step needs."""
    value = lambda key, default: float(sequence.resolve(step.get(key, default), params))
    rec = seq["record"]
    active = {w["channel"] for w in wiring.values()}
    scope.action("run")  # memory depth can only change while running
    scope.set("time.mode", "MAIN")
    for n in scope.channels:
        scope.set(f"ch{n}.on", n in active)
    for name, item in seq["inputs"].items():
        n, probe = wiring[name]["channel"], probe_list[wiring[name]["probe"]]
        ratio = scope.ratio_for(probe["volts_per_unit"])
        full = float(sequence.resolve(step.get("range", item["range"]), params))
        if not full > 0:
            raise ValueError(f"{item['label']}: the range must be above zero")
        center = float(sequence.resolve(item["center"], params))
        if probe["max"] and abs(center) + full > probe["max"] * 1.000001:
            raise ValueError(f"The test expects up to {sequence.fmt(full, probe['unit'])}, but {probe['name']} "
                             f"goes to {sequence.fmt(probe['max'], probe['unit'])}. Choose another probe or a smaller peak.")
        volts = scope.volts_step(full * probe["volts_per_unit"])
        shift = -center * probe["volts_per_unit"]
        if abs(shift) > scope.FINE_OFFSET:  # the scope only shifts further at coarse scales
            volts = max(volts, scope.COARSE_SCALE)
        for key, val in (("coupling", item["coupling"]), ("bandwidth", item["bandwidth"]), ("invert", False),
                         ("ratio", ratio), ("unit", "AMP" if probe["unit"] == "A" else "VOLT"),
                         ("scale", volts * ratio), ("offset", shift * ratio)):
            scope.set(f"ch{n}.{key}", val)
    span, before = value("span", rec["span"]), value("before", rec["before"])
    per_div = scope.time_step(span)
    scope.set("time.scale", per_div)
    trigger = rec.get("trigger")
    if step["when"] == "trigger":
        n = wiring[trigger["on"]]["channel"]
        probe = probe_list[wiring[trigger["on"]]["probe"]]
        ratio = scope.ratio_for(probe["volts_per_unit"])
        level = float(sequence.resolve(trigger["level"], params)) * probe["volts_per_unit"] * ratio
        edge = sequence.resolve(trigger["edge"], params)
        if edge not in sequence.EDGES:
            raise ValueError("The edge to start at must be rising, falling or either.")
        scope.set("time.offset", 6 * per_div - before)
        for key, val in (("mode", "EDGE"), ("source", f"CHAN{n}"), ("coupling", "DC"),
                         ("slope", {"rising": "POS", "falling": "NEG", "either": "RFAL"}[edge]),
                         ("level", level)):
            scope.set(f"trig.{key}", val)
    else:
        scope.set("time.offset", 0)
        scope.set("trig.mode", "EDGE")
        scope.set("trig.source", f"CHAN{min(active)}")
        scope.set("trig.sweep", "AUTO")
    scope.set("acq.type", "NORM")
    points = float(sequence.resolve(rec["points"], params))
    points = min(points, 12 * per_div * scope.sample_rate(len(active)))  # more would record past the screen
    # `points` is meant for the requested span; the scope may only offer a longer one
    scope.set("acq.memory", scope.memory_for(points, len(active)))
    return 12 * per_div


class Run:
    """One pass through a sequence, in its own thread. Poll `view()` for progress."""

    POLL = 0.05

    def __init__(self, scope, seq, params=None, wiring=None, before_step=None):
        self.scope, self.seq = scope, seq
        self.probes = probes.load()
        self.params = sequence.param_values(seq, params)
        self.wiring = check_wiring(seq, wiring, self.probes)
        self.before_step = before_step or (lambda step, run: None)
        self.captures, self.result, self.error = {}, None, None
        self.phase, self.step, self.progress = "setup", 0, 0.0
        self.started = time.time()
        self._go, self._stop = threading.Event(), threading.Event()
        self._thread = threading.Thread(target=self._main, daemon=True)

    def start(self):
        self._thread.start()
        return self

    def join(self, timeout=None):
        self._thread.join(timeout)

    @property
    def active(self):
        return self._thread.is_alive()

    def proceed(self):
        self._go.set()

    def cancel(self):
        self._stop.set()
        self._go.set()

    def force(self):
        if self.phase == "armed":
            self.scope.action("force")

    def view(self):
        step = self.seq["steps"][self.step]
        return {"sequence": self.seq["id"], "phase": self.phase, "step": self.step, "steps": len(self.seq["steps"]),
                "do": step.get("do", ""), "armed": step.get("armed", "Waiting for the trigger."),
                "progress": self.progress, "error": self.error, "active": self.active}

    def _check(self):
        if self._stop.is_set():
            raise InterruptedError

    def _main(self):
        try:
            for i, step in enumerate(self.seq["steps"]):
                self.step, self.progress, self.phase = i, 0.0, "setup"
                self._go.clear()
                self._check()
                self.before_step(step, self)
                span = configure(self.scope, self.seq, step, self.params, self.wiring, self.probes)
                if step.get("do"):
                    self.phase = "prompt"
                    self._go.wait()
                    self._check()
                if step["when"] == "trigger":
                    self.phase = "armed"
                    self.scope.action("single")
                    self.scope.wait_for_stop(self._stop.is_set)
                else:
                    self.phase = "recording"
                    self.scope.action("run")
                    end = time.monotonic() + max(0.5, 2.2 * span)
                    while time.monotonic() < end:
                        self._check()
                        time.sleep(self.POLL)
                    self.scope.action("stop")
                    time.sleep(0.2)
                self.phase = "reading"
                self.captures[step["id"]] = self.scope.record(
                    sorted(w["channel"] for w in self.wiring.values()),
                    progress=lambda f: setattr(self, "progress", f), cancelled=self._stop.is_set)
            self.phase = "working"
            self.evaluate()
            self.phase = "done"
        except InterruptedError:
            self.phase = "cancelled"
        except (LinkError, AnalysisError, ValueError) as exc:
            self.error, self.phase = str(exc), "failed"
        except Exception as exc:  # a bug must reach the screen, not vanish in a thread
            self.error, self.phase = f"Unexpected error: {type(exc).__name__}: {exc}", "failed"

    def evaluate(self, params=None):
        """Work out the results, possibly again with other settings."""
        values = sequence.param_values(self.seq, params) if params is not None else self.params
        self.result = sequence.evaluate(self.seq, self.captures, values, self.wiring, self.probes)
        self.params = values
        return self.result

    def info(self):
        return {"sequence": self.seq["text"] if "text" in self.seq else None, "sequence_id": self.seq["id"],
                "params": self.params, "wiring": self.wiring, "started": self.started,
                "probes": {w["probe"]: self.probes[w["probe"]] for w in self.wiring.values()}}

    @classmethod
    def restore(cls, captures, info):
        """Rebuild a finished run from a saved recording, with the sequence and probes it was made with."""
        if not info.get("sequence"):
            raise ValueError("This recording does not contain its test sequence.")
        seq = sequence.parse(info["sequence"])
        seq["text"] = info["sequence"]
        run = cls.__new__(cls)
        run.scope, run.seq, run.captures = None, seq, captures
        run.probes, run.wiring = info["probes"], info["wiring"]
        run.params = sequence.param_values(seq, info["params"])
        run.error, run.phase, run.step, run.progress = None, "done", len(seq["steps"]) - 1, 1.0
        run.started = info.get("started") or time.time()
        run._go, run._stop = threading.Event(), threading.Event()
        run._thread = threading.Thread(target=lambda: None)
        run.evaluate()
        return run


def json_safe(value):
    """NaN is not valid JSON."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {k: json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(v) for v in value]
    return value
