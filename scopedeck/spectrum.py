# SPDX-License-Identifier: GPL-3.0-or-later
"""Frequency content of a signal, in RMS per component."""

import numpy as np

from .dsp import AnalysisError

# Cosine-sum windows: narrow lines, low leakage, or a true reading of the height.
WINDOWS = {
    "hann": ("Hann", (0.5, 0.5)),
    "blackman-harris": ("Blackman-Harris", (0.35875, 0.48829, 0.14128, 0.01168)),
    "flattop": ("Flat top", (0.21557895, 0.41663158, 0.277263158, 0.083578947, 0.006947368)),
    "none": ("None", (1.0,)),
}
SEGMENT = 1 << 20


def _window(name, n):
    turn = 2 * np.pi * np.arange(n) / n
    return sum((-1) ** k * a * np.cos(k * turn) for k, a in enumerate(WINDOWS[name][1]))


def power(sig, window="hann", segment=SEGMENT):
    """(frequency step, squared RMS per line, resolution). Long recordings are averaged in parts."""
    n = min(sig.y.size, segment)
    if n < 32:
        raise AnalysisError("There are too few points for a spectrum.")
    w = _window(window, n)
    starts = range(0, sig.y.size - n + 1, max(1, n // 2))
    total, mean = 0.0, float(sig.y.mean())
    for start in starts:
        total = total + np.abs(np.fft.rfft((sig.y[start: start + n] - mean) * w)) ** 2
    out = 2 * total / len(starts) / w.sum() ** 2
    out[0] = mean ** 2  # the constant part, not smeared over the first lines
    df = 1 / (n * sig.dt)
    return df, out, df * n * (w ** 2).sum() / w.sum() ** 2


def peaks(df, squared, count=8):
    """The highest separate lines: [(frequency, RMS)]."""
    if squared.size < 8:
        return []
    p = squared.copy()
    p[0] = 0
    middle = p[2:-2]
    hit = np.flatnonzero((middle > p[1:-3]) & (middle >= p[3:-1]) & (middle > p[:-4]) & (middle >= p[4:])) + 2
    # The highest of N lines of pure noise lies about ln(N) / ln(2) above the median; stay well clear of it.
    floor = max(3 * np.log2(p.size) * float(np.median(p[2:])), 1e-7 * float(p.max()))
    hit = hit[p[hit] > floor]
    out = []
    for k in hit[np.argsort(p[hit])[::-1]]:
        a, b, c = np.log(p[k - 1: k + 2] + 1e-300)
        bend = a - 2 * b + c
        shift = 0.5 * (a - c) / bend if bend < 0 else 0.0
        out.append((float((k + shift) * df), float(np.exp((b - 0.25 * (a - c) * shift) / 2))))
        if len(out) == count:
            break
    return out


def columns(df, squared, low=None, high=None, bins=900, log=False):
    """Highest line per screen column, so no peak disappears: (frequencies, RMS values)."""
    top = (squared.size - 1) * df
    low = max(0.0, low or 0.0)
    high = min(top, high or top)
    if log:
        low = max(low, df)
    a, b = int(np.floor(low / df)), min(squared.size - 1, int(np.ceil(high / df)))
    if b - a < 2:
        a, b = max(0, a - 2), min(squared.size - 1, a + 2)
    if b - a <= bins:
        starts = np.arange(a, b + 1)
    elif log:
        starts = np.unique(np.geomspace(max(a, 1), b, bins).astype(int))
    else:
        starts = np.unique(np.linspace(a, b, bins).astype(int))
    part = squared[: b + 1]
    values = np.maximum.reduceat(part, starts)
    # Give each column the frequency of the line it shows.
    ends = np.append(starts[1:], b + 1)
    freq = [int(s + np.argmax(part[s:e])) if e - s > 1 else int(s) for s, e in zip(starts, ends)]
    return (np.array(freq) * df).tolist(), np.sqrt(values).tolist()
