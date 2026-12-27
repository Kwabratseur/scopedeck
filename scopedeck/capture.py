# SPDX-License-Identifier: GPL-3.0-or-later
"""A recording: the raw ADC codes of one acquisition plus everything needed to scale them."""

import io
import json
import time
from dataclasses import dataclass, field
from typing import Dict

import numpy as np


@dataclass
class Trace:
    """One channel. `volts` gives the voltage at the BNC, whatever probe ratio was set."""

    codes: np.ndarray
    gain: float  # BNC volts per code
    zero: float  # code that means 0 V
    error: float = 0.0  # relative gain error of the scope itself

    def volts(self) -> np.ndarray:
        return (self.codes.astype(np.float64) - self.zero) * self.gain

    @property
    def clipped(self) -> float:
        """Fraction of samples stuck at the end of the converter range."""
        if not self.codes.size:
            return 0.0
        return float(np.count_nonzero((self.codes <= 0) | (self.codes >= 255)) / self.codes.size)


@dataclass
class Capture:
    t0: float  # time of the first sample relative to the trigger
    dt: float
    traces: Dict[str, Trace]
    meta: dict = field(default_factory=dict)

    @property
    def points(self) -> int:
        return next(iter(self.traces.values())).codes.size

    @property
    def span(self) -> float:
        return self.points * self.dt


def pack(captures: Dict[str, Capture], info: dict) -> bytes:
    """Store captures and their context in one compressed .npz file."""
    arrays, index = {}, {}
    for step, cap in captures.items():
        index[step] = {
            "t0": cap.t0, "dt": cap.dt, "meta": cap.meta,
            "traces": {n: {"gain": t.gain, "zero": t.zero, "error": t.error} for n, t in cap.traces.items()},
        }
        for name, trace in cap.traces.items():
            arrays[f"{step}/{name}"] = trace.codes
    head = json.dumps({"format": 1, "saved": time.time(), "info": info, "captures": index})
    out = io.BytesIO()
    np.savez_compressed(out, header=np.array(head), **arrays)
    return out.getvalue()


def unpack(blob: bytes):
    """Read a file made by `pack`. Pickled content is refused."""
    try:
        with np.load(io.BytesIO(blob), allow_pickle=False) as data:
            head = json.loads(str(data["header"]))
            if head.get("format") != 1:
                raise ValueError("unknown version")
            captures = {}
            for step, item in head["captures"].items():
                traces = {
                    n: Trace(data[f"{step}/{n}"], t["gain"], t["zero"], t.get("error", 0.0))
                    for n, t in item["traces"].items()
                }
                captures[step] = Capture(item["t0"], item["dt"], traces, item["meta"])
    except Exception as exc:
        raise ValueError(f"This is not a ScopeDeck recording ({exc}).") from exc
    return captures, head["info"]
