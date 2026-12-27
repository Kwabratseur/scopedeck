# SPDX-License-Identifier: GPL-3.0-or-later
import numpy as np
import pytest

from scopedeck import maths, meters, spectrum
from scopedeck.dsp import AnalysisError, Signal

FS = 1_000_000


def sig(y, t0=0.0, unit="V", step=0.0):
    return Signal(t0, 1 / FS, np.asarray(y, float), unit, step=step)


def t(seconds):
    return np.arange(int(seconds * FS)) / FS


def value(name, *signals):
    got, why = meters.read(name, *(meters.Shape(s) for s in signals))
    assert got is not None, why
    return got


@pytest.fixture
def pulses():
    """0 to 5 V, 1 kHz, 25 % high, 20 µs linear edges, 10 % overshoot spikes."""
    x = (t(0.01) * 1000 + 0.1) % 1
    y = 5 * np.clip(x / 0.02, 0, 1) * (x < 0.25) + 5 * np.clip(1 - (x - 0.25) / 0.02, 0, 1) * (x >= 0.25)
    y[(x > 0.03) & (x < 0.033)] = 5.5
    return sig(y)


@pytest.mark.parametrize("name,want", [
    ("peak_to_peak", 5.5), ("highest", 5.5), ("lowest", 0), ("top", 5), ("base", 0), ("amplitude", 5), ("middle", 2.5),
    ("overshoot", 10), ("undershoot", 0), ("rise_time", 16e-6), ("fall_time", 16e-6), ("frequency", 1000), ("period", 1e-3),
    ("high_time", 250e-6), ("low_time", 750e-6), ("duty", 25), ("low_duty", 75), ("slew_up", 250e3), ("slew_down", 250e3),
    ("cycle_mean", 1.2515), ("jitter", 0), ("cycle_area", 1.2515e-3)])
def test_pulse(pulses, name, want):
    assert value(name, pulses) == pytest.approx(want, rel=0.01, abs=1e-3 * 5 if meters.METERS[name]["unit"] == "same" else 1e-9 + 0.01 * want)


def test_edges_are_counted(pulses):
    part = pulses.cut(0, 0.00895)  # ends just before the tenth rising edge
    assert value("rising_edges", part) == 9 and value("falling_edges", part) == 9
    assert value("rising_edges", pulses) == value("falling_edges", pulses) == 10


def test_sine():
    s = sig(3 + 2 * np.sin(2 * np.pi * 50 * t(0.0987)))
    assert value("cycle_mean", s) == pytest.approx(3, rel=1e-3)
    assert value("cycle_rms", s) == pytest.approx(np.sqrt(9 + 2), rel=1e-3)
    assert value("frequency", s) == pytest.approx(50, rel=1e-4)
    assert value("time_highest", s) == pytest.approx(0.005, abs=1e-4)
    assert value("crest_factor", sig(s.y - 3)) == pytest.approx(2 ** 0.5, rel=0.01)
    assert value("area", s) == pytest.approx(3 * 0.0987, rel=0.02)


@pytest.mark.parametrize("degrees", [-120, -30, 0, 45, 170])
def test_phase_and_delay(degrees):
    x = 2 * np.pi * 50 * t(0.1)
    a, b = sig(np.sin(x)), sig(4 * np.sin(x - np.radians(degrees)))
    assert value("phase", a, b) == pytest.approx(degrees, abs=0.2)
    assert value("delay_rising", a, b) == pytest.approx(degrees / 360 / 50, abs=2e-5)
    assert value("delay_falling", a, b) == pytest.approx(degrees / 360 / 50, abs=2e-5)


def test_phase_ignores_distortion():
    x = 2 * np.pi * 50 * t(0.0937)
    current = sig(2 * np.sin(x - 0.6) + 0.9 * np.sin(3 * x - 1.2), unit="A")
    assert value("phase", sig(np.sin(x)), current) == pytest.approx(np.degrees(0.6), abs=0.5)


def test_noise_has_no_lines():
    noise = sig(np.random.default_rng(2).normal(0, 1, 200_000))
    df, p, _ = spectrum.power(noise)
    assert spectrum.peaks(df, p) == []


def test_noise_has_no_frequency():
    noise = np.random.default_rng(1).normal(0, 0.8, 5000).round()
    assert meters.read("frequency", meters.Shape(sig(noise, step=1.0)))[0] is None
    assert "faster than" in meters.read("rise_time", meters.Shape(sig(np.repeat([0, 1, 0, 1], 50))))[1]


def test_every_meter_answers_or_explains():
    flat, one = meters.Shape(sig(np.zeros(100))), meters.Shape(sig(np.arange(100)))
    for name, m in meters.METERS.items():
        for shape in (flat, one):
            got, why = meters.read(name, *[shape] * m["signals"])
            assert (got is None) == bool(why), name


def test_trend_follows_a_growing_signal():
    x = t(1.0)
    t0, step, values = meters.trend("rms", [sig(x * np.sin(2 * np.pi * 50 * x))])
    assert step == pytest.approx(0.02, rel=1e-3) and len(values) == 50
    assert values == sorted(values) and values[-1] == pytest.approx(0.99 / 2 ** 0.5, rel=0.01)


@pytest.mark.parametrize("window", list(spectrum.WINDOWS))
def test_spectrum_reads_rms_per_line(window):
    x = t(0.5)
    df, p, _ = spectrum.power(sig(0.5 + np.sqrt(2) * (np.sin(2 * np.pi * 50 * x) + 0.1 * np.sin(2 * np.pi * 150 * x))), window)
    found = spectrum.peaks(df, p)[:2]
    assert [f for f, _ in found] == pytest.approx([50, 150], abs=0.5)
    assert [v for _, v in found] == pytest.approx([1, 0.1], rel=0.05)
    assert np.sqrt(p[0]) == pytest.approx(0.5)


def test_spectrum_between_two_lines_and_of_a_long_recording():
    x = np.arange(3_000_000) / FS
    df, p, _ = spectrum.power(sig(np.sqrt(2) * np.sin(2 * np.pi * 1000.37 * x)))
    f, v = spectrum.peaks(df, p)[0]
    assert f == pytest.approx(1000.37, abs=0.1) and v == pytest.approx(1, rel=0.03)
    for log in (False, True):
        fs, vs = spectrum.columns(df, p, 100, 5000, 300, log)
        assert len(fs) <= 301 and max(vs) == pytest.approx(1, rel=0.2) and 99 <= fs[0] and fs[-1] <= 5001


def calc(text, **signals):
    return maths.evaluate(maths.parse(text)[0], signals)


def test_formulas_and_units():
    volts, amps = sig(np.full(100, 230.0)), sig(np.full(100, 2.0), unit="A")
    assert calc("ch1 * ch2", ch1=volts, ch2=amps).unit == "W"
    assert calc("ch1 / ch2", ch1=volts, ch2=amps).unit == "Ω"
    assert calc("(ch1 - 30) / 2 + 1k", ch1=volts).y[0] == pytest.approx(1100)
    assert calc("-ch1 * 20m", ch1=volts).y[0] == pytest.approx(-4.6)
    x = t(0.2)
    assert calc("rms(ch1, 20m)", ch1=sig(np.sin(2 * np.pi * 50 * x))).y == pytest.approx(2 ** -0.5, rel=1e-3)
    assert calc("derivative(integrate(ch1))", ch1=sig(np.sin(x))).y[500] == pytest.approx(np.sin(x)[500], rel=1e-2)
    assert calc("ch1 / ch2", ch1=volts, ch2=sig(np.zeros(100))).y.max() == 0


def test_signals_with_another_time_step_are_lined_up():
    x = t(0.2)
    s = sig(np.sin(2 * np.pi * 50 * x))
    assert np.abs(calc("ch1 - lowpass(ch1, 5k)", ch1=s).cut(0.02, 0.18).y).max() < 0.01


@pytest.mark.parametrize("text", ["", "ch9", "1 + 2", "ch1.y", "__import__('os')", "ch1 ** 9", "rms(ch1)", "rms(ch1, ch2)",
                                  "ch1 if ch1 else ch2", "ch1[0]", "lambda: 1", "f'{ch1}'", "(" * 400 + "ch1", "ch1 and ch2"])
def test_formulas_can_do_nothing_else(text):
    with pytest.raises(ValueError):
        maths.parse(text)


def test_missing_channel_is_explained():
    with pytest.raises(AnalysisError, match="CH2 is not shown"):
        calc("ch1 - ch2", ch1=sig(np.ones(10)))
