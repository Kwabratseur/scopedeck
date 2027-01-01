# SPDX-License-Identifier: GPL-3.0-or-later
"""Signals and the building blocks that test sequences are made of.

SIGNAL_OPS turn signals into signals, MEASURE_OPS turn a signal into one number.
To add a block, write a function and decorate it; it is then available in every sequence.
"""

import inspect
from dataclasses import dataclass, replace

import numpy as np


class AnalysisError(Exception):
    """The recording cannot answer this question; the message says why."""


@dataclass
class Signal:
    t0: float
    dt: float
    y: np.ndarray
    unit: str = "V"
    gain_error: float = 0.0  # relative, from the probe's data sheet
    offset_error: float = 0.0  # absolute, in `unit`
    step: float = 0.0  # smallest difference the converter can see, 0 when unknown
    ac_error: float = 0.0  # extra constant error for alternating current, in `unit`
    rounding: float = 0.0  # half a converter step when there is too little noise to average it away

    @property
    def t1(self):
        return self.t0 + (self.y.size - 1) * self.dt

    def cut(self, start=None, stop=None):
        a = 0 if start is None else int(np.ceil((start - self.t0) / self.dt - 1e-9))
        b = self.y.size if stop is None else int(np.floor((stop - self.t0) / self.dt + 1e-9)) + 1
        a, b = max(a, 0), min(b, self.y.size)
        if b - a < 2:
            raise AnalysisError("The recording does not cover the requested time window.")
        return replace(self, t0=self.t0 + a * self.dt, y=self.y[a:b])


SIGNAL_OPS, MEASURE_OPS = {}, {}


def signal_op(func):
    SIGNAL_OPS[func.__name__] = func
    return func


def measure_op(unit="same", spread="gain"):
    """unit: 'same', 's', 'Hz', '%', '', 'squared·s' or 'times second'. spread: how probe error carries over."""

    def wrap(func):
        MEASURE_OPS[func.__name__] = (func, unit, spread)
        return func

    return wrap


def arguments(func):
    """(all, required) keyword names of a block, without its signal inputs."""
    params = [p for p in inspect.signature(func).parameters.values() if p.kind is p.KEYWORD_ONLY]
    return {p.name for p in params}, {p.name for p in params if p.default is p.empty}


def inputs(func):
    return [p.name for p in inspect.signature(func).parameters.values() if p.kind is not p.KEYWORD_ONLY]


# -- signal to signal ---------------------------------------------------------


@signal_op
def zero(of, *, method="before", until=0.0):
    """Remove the constant part. method: before (mean of everything before `until`), mean, none."""
    if method == "none":
        return of
    if method == "mean":
        return replace(of, y=of.y - of.y.mean(), offset_error=0.0)
    if method != "before":
        raise AnalysisError(f"Unknown zero method: {method}")
    part = of.cut(None, until)
    return replace(of, y=of.y - part.y.mean(), offset_error=0.0)


@signal_op
def subtract_mean_of(of, reference):
    """Subtract the average of another recording, for example a zero measurement."""
    return replace(of, y=of.y - reference.y.mean(), offset_error=0.0)


def _filtered(of, cutoff, make):
    """Average neighbouring samples first, which also lowers noise, then apply the kernel without delay."""
    fs = 1 / of.dt
    if cutoff <= 0:
        raise AnalysisError("The low-pass frequency must be above zero.")
    if cutoff > 0.4 * fs:
        return of
    k = max(1, int(fs / (10 * cutoff)))
    n = of.y.size // k
    y = of.y[: n * k].reshape(n, k).mean(axis=1) if k > 1 else of.y
    dt = of.dt * k
    taps = int((11 if make is _sharp else 1.2) / (cutoff * dt)) | 1
    if y.size <= taps:
        raise AnalysisError(
            f"The recording is too short for a {cutoff:g} Hz low-pass. Record a longer time or raise the frequency.")
    m = np.arange(taps) - taps // 2
    h = make(cutoff * dt * m, taps)
    h /= h.sum()
    padded = np.pad(y, taps // 2, mode="reflect")
    size = 1 << int(np.ceil(np.log2(padded.size + taps)))
    out = np.fft.irfft(np.fft.rfft(padded, size) * np.fft.rfft(h, size), size)
    return replace(of, t0=of.t0 + (k - 1) / 2 * of.dt, dt=dt, y=out[taps - 1: taps - 1 + y.size])


def _sharp(x, taps):
    return np.sinc(2 * x) * np.blackman(taps)


def _gentle(x, taps):
    return np.exp(-0.5 * (x * 2 * np.pi / np.sqrt(np.log(2))) ** 2)  # Gaussian, 3 dB down at the cutoff


@signal_op
def lowpass(of, *, cutoff):
    """Low-pass with a sharp limit. It adds some 7 % overshoot to a steep step; use smooth for peaks and steps."""
    return _filtered(of, cutoff, _sharp)


@signal_op
def smooth(of, *, cutoff):
    """Gentle low-pass that never makes a peak higher or a dip deeper than it was."""
    return _filtered(of, cutoff, _gentle)


@signal_op
def highpass(of, *, cutoff):
    """What a low-pass at the same frequency removes."""
    slow = lowpass(of, cutoff=cutoff)
    t = of.t0 + np.arange(of.y.size) * of.dt
    ts = slow.t0 + np.arange(slow.y.size) * slow.dt
    return replace(of, y=of.y - np.interp(t, ts, slow.y), offset_error=0.0)


def _rolling(y, window, dt):
    w = int(round(window / dt))
    if w < 2:
        raise AnalysisError("The averaging window is shorter than two samples.")
    if y.size <= w:
        raise AnalysisError(f"The recording is shorter than the {window * 1e3:g} ms averaging window.")
    c = np.concatenate(([0.0], np.cumsum(y)))
    return (c[w:] - c[:-w]) / w, (w - 1) / 2 * dt


@signal_op
def rolling_rms(of, *, window):
    """True RMS over a sliding window, constant part included."""
    y, shift = _rolling(of.y ** 2, window, of.dt)
    return replace(of, t0=of.t0 + shift, y=np.sqrt(np.clip(y, 0, None)))


@signal_op
def rolling_mean(of, *, window):
    """Average over a sliding window: the direct-current part."""
    y, shift = _rolling(of.y, window, of.dt)
    return replace(of, t0=of.t0 + shift, y=y, ac_error=0.0)


@signal_op
def absolute(of):
    return replace(of, y=np.abs(of.y))


@signal_op
def scale(of, *, factor, unit=None):
    return replace(of, y=of.y * factor, unit=unit or of.unit, offset_error=of.offset_error * abs(factor),
                   step=of.step * abs(factor), rounding=of.rounding * abs(factor), ac_error=of.ac_error * abs(factor))


def _aligned(a, b):
    t0, t1 = max(a.t0, b.t0), min(a.t1, b.t1)
    if t1 <= t0:
        raise AnalysisError("The two signals do not overlap in time.")
    dt = max(a.dt, b.dt)
    t = np.arange(t0, t1, dt)
    grid = lambda s: np.interp(t, s.t0 + np.arange(s.y.size) * s.dt, s.y)
    return t0, dt, grid(a), grid(b)


@signal_op
def multiply(of, by):
    """Product of two signals, for example voltage times current."""
    t0, dt, ya, yb = _aligned(of, by)
    unit = "W" if {of.unit, by.unit} == {"V", "A"} else f"{of.unit}·{by.unit}"
    return Signal(t0, dt, ya * yb, unit, of.gain_error + by.gain_error, 0.0)


@signal_op
def subtract(of, minus):
    t0, dt, ya, yb = _aligned(of, minus)
    return Signal(t0, dt, ya - yb, of.unit, of.gain_error + minus.gain_error, of.offset_error + minus.offset_error)


# -- signal to number ---------------------------------------------------------


@measure_op(spread="gain, ac")
def highest(of):
    return of.y.max()


@measure_op(spread="gain, ac")
def lowest(of):
    return of.y.min()


@measure_op(spread="gain, ac")
def peak(of):
    """Largest distance from zero, in either direction."""
    return np.abs(of.y).max()


@measure_op(spread="gain only, ac")
def peak_to_peak(of):
    return of.y.max() - of.y.min()


@measure_op()
def mean(of):
    return of.y.mean()


@measure_op(spread="gain, ac")
def rms(of):
    return np.sqrt((of.y ** 2).mean())


@measure_op(spread="gain only")
def ripple_rms(of):
    """RMS without the constant part."""
    return of.y.std()


@measure_op(unit="s", spread="")
def longest_above(of, *, level):
    """Longest uninterrupted time above a level."""
    hit = np.concatenate(([0], (of.y > level).astype(np.int8), [0]))
    edge = np.diff(hit)
    runs = np.flatnonzero(edge == -1) - np.flatnonzero(edge == 1)
    return (runs.max() if runs.size else 0) * of.dt


@measure_op(unit="s", spread="")
def first_above(of, *, level):
    """Time at which the signal first passes a level."""
    where = np.flatnonzero(of.y > level)
    if not where.size:
        raise AnalysisError("The signal never reaches the level.")
    return of.t0 + where[0] * of.dt


@measure_op(unit="squared·s", spread="double")
def squared_integral(of):
    """Integral of the square: I²t for a current."""
    return (of.y ** 2).sum() * of.dt


@measure_op(unit="Hz", spread="")
def frequency(of):
    y = of.y - of.y.mean()
    band = 0.2 * np.abs(y).max()
    state = np.where(y > band, 1, np.where(y < -band, -1, 0))
    idx = np.flatnonzero(state)
    if idx.size < 2:
        raise AnalysisError("No repeating signal found.")
    s = state[idx]
    rising = idx[1:][(s[1:] == 1) & (s[:-1] == -1)]
    if rising.size < 3:
        raise AnalysisError("Fewer than two full periods in the recording.")
    return (rising.size - 1) / ((rising[-1] - rising[0]) * of.dt)


def _component(of, freq):
    n = int(np.floor(of.y.size * of.dt * freq + 1e-6))
    if n < 1:
        raise AnalysisError(f"The recording is shorter than one period of {freq:g} Hz.")
    m = min(of.y.size, int(round(n / freq / of.dt)))
    y = of.y[:m]
    t = np.arange(m) * of.dt
    basis = np.column_stack((np.cos(2 * np.pi * freq * t), np.sin(2 * np.pi * freq * t), np.ones(m)))
    a, b, _ = np.linalg.lstsq(basis, y, rcond=None)[0]
    return np.hypot(a, b) / np.sqrt(2)


@measure_op(spread="gain only, ac")
def harmonic(of, *, base=50.0, order=1):
    """RMS of one harmonic."""
    return _component(of, base * order)


@measure_op(unit="%", spread="")
def distortion(of, *, base=50.0, orders=15):
    """Total harmonic distortion relative to the fundamental."""
    first = _component(of, base)
    if first <= 0:
        raise AnalysisError("There is no fundamental to compare with.")
    rest = sum(_component(of, base * k) ** 2 for k in range(2, int(orders) + 1) if base * k < 0.4 / of.dt)
    return 100 * np.sqrt(rest) / first


def _levels(of):
    n = of.y.size
    low, high = of.y[: max(2, n // 20)].mean(), of.y[-max(2, n // 10):].mean()
    if abs(high - low) < 3 * of.y[: max(2, n // 20)].std() + 1e-12:
        raise AnalysisError("There is no clear step in this recording.")
    return low, high


def _cross(of, level, up):
    where = np.flatnonzero(of.y >= level if up else of.y <= level)
    if not where.size:
        raise AnalysisError("The step does not reach its end level.")
    return where[0] * of.dt


@measure_op(unit="s", spread="")
def rise_time(of):
    """10 to 90 % time of a step, rising or falling."""
    low, high = _levels(of)
    up = high > low
    return _cross(of, low + 0.9 * (high - low), up) - _cross(of, low + 0.1 * (high - low), up)


@measure_op(unit="%", spread="")
def overshoot(of):
    low, high = _levels(of)
    top = of.y.max() if high > low else of.y.min()
    return max(0.0, 100 * (top - high) / (high - low))


@measure_op(unit="s", spread="")
def settling_time(of, *, band=0.02):
    """Time from the start of the step until it stays within ± band of the end level."""
    low, high = _levels(of)
    start = _cross(of, low + 0.1 * (high - low), high > low)
    out = np.flatnonzero(np.abs(of.y - high) > band * abs(high - low))
    return max(0.0, (out[-1] + 1) * of.dt - start) if out.size else 0.0


@measure_op(spread="gain only")
def step_level(of):
    """Level at the end of a step."""
    return _levels(of)[1]


# -- drawing ------------------------------------------------------------------


def envelope(sig: Signal, start=None, stop=None, bins=1100):
    """Lowest and highest value per screen column, so short spikes stay visible when zoomed out."""
    start = sig.t0 if start is None else max(start, sig.t0)
    stop = sig.t1 if stop is None else min(stop, sig.t1)
    try:
        part = sig.cut(start - sig.dt, stop + sig.dt)
    except AnalysisError:
        return {"t0": start, "dt": sig.dt, "lo": [], "hi": None}
    y = part.y
    if y.size <= 2 * bins:
        return {"t0": part.t0, "dt": part.dt, "lo": y.tolist(), "hi": None}
    k = int(np.ceil(y.size / bins))
    n = y.size // k
    blocks = y[: n * k].reshape(n, k)
    return {"t0": part.t0 + (k - 1) / 2 * part.dt, "dt": part.dt * k,
            "lo": blocks.min(axis=1).tolist(), "hi": blocks.max(axis=1).tolist()}
