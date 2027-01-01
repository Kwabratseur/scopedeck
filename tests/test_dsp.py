# SPDX-License-Identifier: GPL-3.0-or-later
import numpy as np
import pytest

from scopedeck import dsp
from scopedeck.dsp import AnalysisError, Signal

FS = 100_000


def sig(func, span=0.5, t0=0.0, **kw):
    t = t0 + np.arange(int(span * FS)) / FS
    return Signal(t0, 1 / FS, func(t), "A", **kw)


def sine(t, rms=1.0, f=50):
    return rms * np.sqrt(2) * np.sin(2 * np.pi * f * t)


def measure(name, s, **kw):
    return dsp.MEASURE_OPS[name][0](s, **kw)


def test_lowpass_keeps_slow_and_removes_fast():
    out = dsp.lowpass(sig(lambda t: sine(t) + sine(t, 1, 20_000)), cutoff=2000)
    middle = out.cut(0.1, 0.4)
    assert measure("rms", middle) == pytest.approx(1, rel=0.005)
    assert measure("harmonic", middle, base=50) == pytest.approx(1, rel=0.005)


def test_lowpass_does_not_shift_time():
    out = dsp.lowpass(sig(lambda t: (t >= 0.25).astype(float)), cutoff=1000)
    crossing = out.t0 + np.flatnonzero(out.y >= 0.5)[0] * out.dt
    assert crossing == pytest.approx(0.25, abs=2 * out.dt)


def test_lowpass_refuses_too_short_recording():
    with pytest.raises(AnalysisError, match="too short"):
        dsp.lowpass(sig(sine, span=0.01), cutoff=100)


def test_rolling_rms_and_mean_of_sine_with_offset():
    s = sig(lambda t: sine(t, 3) + 4)
    assert dsp.rolling_rms(s, window=0.02).y == pytest.approx(5, rel=1e-3)
    assert dsp.rolling_mean(s, window=0.02).y == pytest.approx(4, rel=1e-3)


def test_longest_above_counts_the_longest_run_only():
    s = sig(lambda t: ((t > 0.1) & (t < 0.13) | (t > 0.3) & (t < 0.31)).astype(float))
    assert measure("longest_above", s, level=0.5) == pytest.approx(0.03, abs=2e-5)
    assert measure("longest_above", s, level=2) == 0


def test_zero_uses_only_the_part_before():
    s = sig(lambda t: 0.5 + (t >= 0) * 2, span=0.4, t0=-0.1, offset_error=0.1)
    out = dsp.zero(s, until=-0.001)
    assert out.cut(0.01, 0.2).y == pytest.approx(2)
    assert out.offset_error == 0
    assert dsp.zero(s, method="none") is s


def test_frequency_and_distortion():
    s = sig(lambda t: sine(t, 1, 60) + sine(t, 0.1, 180))
    assert measure("frequency", s) == pytest.approx(60, rel=1e-3)
    assert measure("distortion", s, base=60) == pytest.approx(10, rel=0.01)


def test_step_measurements():
    s = sig(lambda t: 1 - np.exp(-np.clip(t, 0, None) / 0.01), span=0.4, t0=-0.05)
    assert measure("rise_time", s) == pytest.approx(0.01 * np.log(9), rel=0.01)
    assert measure("overshoot", s) == pytest.approx(0, abs=0.1)
    with pytest.raises(AnalysisError, match="no clear step"):
        measure("rise_time", sig(lambda t: t * 0))


def test_squared_integral_of_constant():
    assert measure("squared_integral", sig(lambda t: t * 0 + 10, span=0.01)) == pytest.approx(1)


def test_power_from_two_signals():
    volts, amps = Signal(0, 1 / FS, sine(np.arange(10000) / FS, 230), "V"), sig(lambda t: sine(t, 2), span=0.1)
    power = dsp.multiply(volts, amps)
    assert power.unit == "W"
    assert power.y.mean() == pytest.approx(460, rel=1e-2)


def test_envelope_keeps_a_single_sample_spike():
    s = sig(lambda t: t * 0)
    s.y[12345] = 7
    env = dsp.envelope(s, bins=500)
    assert max(env["hi"]) == 7 and len(env["hi"]) <= 500


def test_smooth_adds_no_overshoot():
    y = np.r_[np.zeros(50_000), np.ones(50_000)]
    sig = dsp.Signal(0, 1e-6, y)
    assert dsp.smooth(sig, cutoff=2000).y.max() <= 1 + 1e-9
    assert dsp.lowpass(sig, cutoff=2000).y.max() > 1.03
    t = np.arange(100_000) * 1e-6
    wave = dsp.smooth(dsp.Signal(0, 1e-6, np.sin(2 * np.pi * 2000 * t)), cutoff=2000)
    assert wave.cut(0.02, 0.08).y.max() == pytest.approx(2 ** -0.5, rel=0.02)
