# SPDX-License-Identifier: GPL-3.0-or-later
"""The measurements of the scope and recording views.

METERS is the only list: the interface and the search are built from it. To add a measurement, write a
function that takes a Shape (two for a measurement between signals) and decorate it.
"""

from functools import cached_property

import numpy as np

from .dsp import AnalysisError, Signal

METERS = {}


def meter(label, group, unit="same", words="", signals=1):
    """unit: 'same', 's', 'Hz', '%', '°', '', 'per second' or 'times second'."""

    def wrap(func):
        METERS[func.__name__] = dict(label=label, group=group, unit=unit, words=words, signals=signals, func=func,
                                     hint=(func.__doc__ or "").strip())
        return func

    return wrap


class Edges:
    """Every passage from the low to the high level or back, with times between samples."""

    def __init__(self, first, middle, last, samples):
        self.first, self.middle, self.last, self.samples = first, middle, last, samples

    def __len__(self):
        return len(self.middle)


class Shape:
    """What the measurements need to know about a signal, each worked out once."""

    def __init__(self, sig: Signal, part=0.1):
        """part: where an edge begins and ends, as a part of the amplitude."""
        if not 0 < part < 0.5:
            raise AnalysisError("An edge must begin between 0 and half of the amplitude.")
        self.part = part
        if sig.y.size < 8:
            raise AnalysisError("There are too few points here.")
        self.sig, self.y = sig, sig.y

    @cached_property
    def lo(self):
        return float(self.y.min())

    @cached_property
    def hi(self):
        return float(self.y.max())

    @cached_property
    def levels(self):
        """The flat levels a signal rests at. A signal without them gets its extremes."""
        lo, hi = self.lo, self.hi
        if hi <= lo:
            return lo, hi
        count, bounds = np.histogram(self.y, 128, (lo, hi))
        width = bounds[1] - bounds[0]

        def flat(part, start, extreme):
            k = start + int(np.argmax(part))
            if count[k] < 0.05 * self.y.size:
                return extreme
            near = self.y[np.abs(self.y - bounds[k] - width / 2) <= 1.5 * width]
            return float(near.mean())

        return flat(count[:50], 0, lo), flat(count[78:], 78, hi)

    @cached_property
    def _edges(self):
        base, top = self.levels
        size = top - base
        if size <= 0 or self.hi - self.lo <= 10 * self.sig.step:
            raise AnalysisError("The signal is too small for this. Zoom in vertically.")
        y, dt, t0 = self.y, self.sig.dt, self.sig.t0
        low, mid, high = base + self.part * size, base + 0.5 * size, base + (1 - self.part) * size
        state = (y >= high).astype(np.int8) - (y <= low).astype(np.int8)
        known = np.flatnonzero(state)
        s = state[known]
        turn = np.flatnonzero(s[1:] != s[:-1])
        a, b, up = known[turn], known[turn + 1], s[turn + 1] == 1
        above = y >= mid
        flips = np.flatnonzero(above[1:] != above[:-1])

        def between(i, level):
            return t0 + dt * (i + (level - y[i]) / (y[i + 1] - y[i]))

        def pick(which, first, last):
            i, j = a[which], b[which]
            m = flips[np.searchsorted(flips, i)] if i.size else i
            return Edges(between(i, first), between(m, mid), between(j - 1, last), j - i)

        return pick(up, low, high), pick(~up, high, low)

    @property
    def rising(self):
        return self._edges[0]

    @property
    def falling(self):
        return self._edges[1]

    @cached_property
    def starts(self):
        """Times at which a new period begins."""
        best = max(self._edges, key=len)
        if len(best) < 2:
            raise AnalysisError("There is less than one full period here.")
        return best.middle

    @cached_property
    def period(self):
        return float((self.starts[-1] - self.starts[0]) / (len(self.starts) - 1))

    @cached_property
    def cycles(self):
        """The part that holds a whole number of periods."""
        return self.sig.cut(self.starts[0], self.starts[-1]).y

    def widths(self, high):
        opens, closes = (self.rising, self.falling) if high else (self.falling, self.rising)
        k = np.searchsorted(closes.middle, opens.middle)
        ok = k < len(closes)
        if not ok.any():
            raise AnalysisError("There is no complete pulse here.")
        return float((closes.middle[k[ok]] - opens.middle[ok]).mean())


# -- level ----------------------------------------------------------------------


@meter("Peak to peak", "Level", words="vpp ripple swing pk-pk")
def peak_to_peak(s):
    return s.hi - s.lo


@meter("Highest", "Level", words="maximum vmax peak")
def highest(s):
    return s.hi


@meter("Lowest", "Level", words="minimum vmin")
def lowest(s):
    return s.lo


@meter("Mean", "Level", words="average vavg dc direct current")
def mean(s):
    return s.y.mean()


@meter("RMS", "Level", words="vrms effective ac+dc")
def rms(s):
    return np.sqrt((s.y ** 2).mean())


@meter("RMS without DC", "Level", words="ac rms ripple standard deviation noise")
def ac_rms(s):
    return s.y.std()


@meter("Mean, whole periods", "Level", words="cycle average dc")
def cycle_mean(s):
    return s.cycles.mean()


@meter("RMS, whole periods", "Level", words="cycle rms true")
def cycle_rms(s):
    return np.sqrt((s.cycles ** 2).mean())


@meter("Crest factor", "Level", unit="", words="peak to rms ratio")
def crest_factor(s):
    """Largest distance from zero, divided by RMS."""
    value = rms(s)
    if value <= 0:
        raise AnalysisError("The signal is zero.")
    return max(abs(s.hi), abs(s.lo)) / value


@meter("Top level", "Pulse shape", words="vtop high flat")
def top(s):
    """The level the signal rests at when high, without overshoot."""
    return s.levels[1]


@meter("Base level", "Pulse shape", words="vbase low flat")
def base(s):
    """The level the signal rests at when low, without undershoot."""
    return s.levels[0]


@meter("Amplitude", "Pulse shape", words="vamp top base")
def amplitude(s):
    """Top level minus base level."""
    return s.levels[1] - s.levels[0]


@meter("Middle", "Pulse shape", words="vmid half")
def middle(s):
    return sum(s.levels) / 2


@meter("Overshoot", "Pulse shape", unit="%", words="ringing peak")
def overshoot(s):
    size = amplitude(s)
    if size <= 0:
        raise AnalysisError("There are no two levels to compare.")
    return 100 * (s.hi - s.levels[1]) / size


@meter("Undershoot", "Pulse shape", unit="%", words="preshoot ringing")
def undershoot(s):
    size = amplitude(s)
    if size <= 0:
        raise AnalysisError("There are no two levels to compare.")
    return 100 * (s.levels[0] - s.lo) / size


def _slope_time(edges):
    if not len(edges):
        raise AnalysisError("There is no such edge here.")
    if np.median(edges.samples) <= 2:
        raise AnalysisError("The edge is faster than these points can show. Zoom in, or record with more memory.")
    return float((edges.last - edges.first).mean())


@meter("Rise time", "Pulse shape", unit="s", words="10 90 edge speed")
def rise_time(s):
    """From 10 to 90 % of the amplitude."""
    return _slope_time(s.rising)


@meter("Fall time", "Pulse shape", unit="s", words="90 10 edge speed")
def fall_time(s):
    """From 90 to 10 % of the amplitude."""
    return _slope_time(s.falling)


@meter("Slew rate up", "Pulse shape", unit="per second", words="volts per second slope")
def slew_up(s):
    return 0.8 * amplitude(s) / _slope_time(s.rising)


@meter("Slew rate down", "Pulse shape", unit="per second", words="volts per second slope")
def slew_down(s):
    return 0.8 * amplitude(s) / _slope_time(s.falling)


# -- time -----------------------------------------------------------------------


@meter("Frequency", "Time", unit="Hz", words="hertz rate")
def frequency(s):
    return 1 / s.period


@meter("Period", "Time", unit="s", words="cycle time")
def period(s):
    return s.period


@meter("Period jitter", "Time", unit="s", words="stability variation cycle")
def jitter(s):
    """Standard deviation of the periods."""
    if len(s.starts) < 4:
        raise AnalysisError("This needs at least three full periods.")
    return np.diff(s.starts).std()


@meter("High time", "Time", unit="s", words="positive pulse width on")
def high_time(s):
    return s.widths(True)


@meter("Low time", "Time", unit="s", words="negative pulse width off")
def low_time(s):
    return s.widths(False)


@meter("Duty cycle", "Time", unit="%", words="pwm positive high")
def duty(s):
    """High time as part of the period."""
    return 100 * s.widths(True) / s.period


@meter("Low duty cycle", "Time", unit="%", words="pwm negative low")
def low_duty(s):
    return 100 * s.widths(False) / s.period


@meter("Time of highest", "Time", unit="s", words="tmax peak moment")
def time_highest(s):
    return s.sig.t0 + int(np.argmax(s.y)) * s.sig.dt


@meter("Time of lowest", "Time", unit="s", words="tmin moment")
def time_lowest(s):
    return s.sig.t0 + int(np.argmin(s.y)) * s.sig.dt


@meter("Rising edges", "Count and area", unit="", words="pulses count")
def rising_edges(s):
    return len(s.rising)


@meter("Falling edges", "Count and area", unit="", words="pulses count")
def falling_edges(s):
    return len(s.falling)


@meter("Area", "Count and area", unit="times second", words="integral charge coulomb")
def area(s):
    """Integral over time. For a current this is the charge."""
    return s.y.sum() * s.sig.dt


@meter("Area per period", "Count and area", unit="times second", words="integral charge cycle")
def cycle_area(s):
    return s.cycles.mean() * s.period


# -- between two signals ----------------------------------------------------------


def _delay(a, b):
    if not len(a) or not len(b):
        raise AnalysisError("Both signals need such an edge here.")
    k = np.clip(np.searchsorted(b.middle, a.middle), 1, max(len(b) - 1, 1))
    options = np.stack([b.middle[k - 1], b.middle[np.minimum(k, len(b) - 1)]]) - a.middle
    return float(np.median(np.where(np.abs(options[0]) <= np.abs(options[1]), options[0], options[1])))


@meter("Delay, rising edges", "Between two signals", unit="s", words="propagation skew", signals=2)
def delay_rising(a, b):
    """Positive when the second signal comes later."""
    return _delay(a.rising, b.rising)


@meter("Delay, falling edges", "Between two signals", unit="s", words="propagation skew", signals=2)
def delay_falling(a, b):
    """Positive when the second signal comes later."""
    return _delay(a.falling, b.falling)


def _angle(s, freq):
    """Phase of one frequency, referred to time zero."""
    k = max(1, int(1 / (freq * s.sig.dt * 256)))  # 256 points per period are enough
    n = s.y.size // k
    y = s.y[: n * k].reshape(n, k).mean(axis=1)
    t = s.sig.t0 + ((k - 1) / 2 + np.arange(n) * k) * s.sig.dt
    return np.angle(((y - y.mean()) * np.hanning(n) * np.exp(-2j * np.pi * freq * t)).sum())


@meter("Phase", "Between two signals", unit="°", words="angle degrees shift cos phi", signals=2)
def phase(a, b):
    """Of the basic frequency, so distortion does not matter. Positive when the second signal comes later."""
    if b.hi - b.lo <= 10 * b.sig.step:
        raise AnalysisError("The second signal is too small for this. Zoom in vertically.")
    part = Shape(b.sig.cut(a.sig.t0, a.sig.t1))
    turn = np.degrees(_angle(a, 1 / a.period) - _angle(part, 1 / a.period))
    return (turn + 180) % 360 - 180


def unit_of(name, sig):
    rule = METERS[name]["unit"]
    return {"same": sig.unit, "per second": f"{sig.unit}/s", "times second": f"{sig.unit}s"}.get(rule, rule)


def read(name, *shapes):
    """(value, "") or (None, why not)."""
    try:
        value = float(METERS[name]["func"](*shapes))
        return (value, "") if np.isfinite(value) else (None, "There is no answer for this signal.")
    except AnalysisError as exc:
        return None, str(exc)


def trend(name, sigs, pieces=100):
    """The same measurement over successive pieces of the recording: (t0, step, values)."""
    first = sigs[0]
    span = first.y.size * first.dt
    try:
        cycle = Shape(first).period
    except AnalysisError:
        cycle = 0
    need = span / pieces
    if METERS[name]["signals"] == 2 or METERS[name]["unit"] in ("Hz", "s", "%"):
        need = max(need, 3 * cycle)
    size = np.ceil(need / cycle) * cycle if cycle and need < 200 * cycle else need
    size = max(size, 16 * max(s.dt for s in sigs))
    count = int(span / size + 1e-9)
    if count < 3:
        return None
    values = []
    for i in range(count):
        a = first.t0 + i * size
        try:
            values.append(read(name, *(Shape(s.cut(a, a + size - s.dt)) for s in sigs))[0])
        except AnalysisError:
            values.append(None)
    return first.t0 + size / 2, size, values
