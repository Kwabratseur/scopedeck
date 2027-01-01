# SPDX-License-Identifier: GPL-3.0-or-later
import textwrap

import numpy as np
import pytest

from scopedeck import probes, sequence
from scopedeck.capture import Capture, Trace, pack, unpack
from scopedeck.sequence import SequenceError, calculate

GOOD = textwrap.dedent("""
    schema: 1
    id: demo
    name: Demo
    inputs:
      a: {label: A, quantity: current, range: "=top"}
    params:
      top: {label: Top, unit: A, default: 1e-1}
    record:
      span: 0.1
      trigger: {on: a, level: "=top / 2"}
    signals:
      slow: {op: rolling_mean, of: a, window: 0.01}
    measure:
      m: {op: mean, of: slow, label: Mean}
      twice: {value: m * 2, unit: A, label: Twice}
    verdict:
      - {if: m > top, status: fail, say: "{m} is above {top}"}
      - {status: pass, otherwise: true, say: "{m} is fine"}
""")


def test_bundled_files_are_all_valid():
    found, broken = sequence.load_all()
    assert broken == []
    assert len(found) == 22
    assert set(p["quantity"] for p in probes.load().values()) == {"current", "voltage"}


def test_yaml_surprises_are_gone():
    seq = sequence.parse(GOOD)
    assert seq["record"]["trigger"]["on"] == "a"  # plain YAML 1.1 turns this key into True
    assert seq["params"]["top"]["default"] == 0.1  # and this value into text


@pytest.mark.parametrize("old, new, message", [
    ("of: slow", "of: sloww", "no signal called 'sloww'"),
    ("op: rolling_mean", "op: rolling_meen", "op must be one of"),
    ("window: 0.01", "windw: 0.01", "unknown field windw"),
    ("=top / 2", "=tpo / 2", "unknown name tpo"),
    ("m > top", "m > ", "Cannot read the expression"),
    ("{m} is fine", "{q} is fine", r"unknown name \{q\}"),
    ("schema: 1", "schema: 9", "schema 9 is not supported"),
    ("id: demo", "id: ../x", "id may contain only"),
    (", window: 0.01", "", "window is missing"),
])
def test_mistakes_get_a_clear_message(old, new, message):
    assert old in GOOD
    with pytest.raises(SequenceError, match=message):
        sequence.parse(GOOD.replace(old, new))


@pytest.mark.parametrize("bad", ["__import__('os')", "a.b", "a[0]", "2 ** 9", "(lambda: 1)()", "[1][0]", "open('x')"])
def test_expressions_cannot_do_anything_else(bad):
    with pytest.raises(SequenceError):
        calculate(bad, {"a": 1})


def test_calculate():
    assert calculate("max(a, 2) * 3 - 1", {"a": 1}) == 5
    assert calculate("0 < a <= 1 and not a > 1", {"a": 1}) is True


def capture(value, clip=False):
    rng = np.random.default_rng(1)
    codes = np.clip(np.round(127 + value * 100 + rng.normal(0, 0.5, 100_000)), 0, 255).astype(np.uint8)
    if clip:
        codes[500:510] = 255
    return {"main": Capture(-0.01, 1e-6, {"ch1": Trace(codes, 0.001, 127, 0.03)}, {})}


def evaluate(caps, probe="pico-ta189", params=None):
    seq = sequence.parse(GOOD)
    return sequence.evaluate(seq, caps, sequence.param_values(seq, params), {"a": {"channel": 1, "probe": probe}}, probes.load())


def test_evaluate_scales_with_the_probe_and_adds_up_errors():
    res = evaluate(capture(0.05))  # 5 codes = 5 mV at the BNC = 50 mA with 100 mV/A
    m = res["results"][0]
    assert m["value"] == pytest.approx(0.05, rel=0.01)
    assert m["spread"] == pytest.approx(0.05 * 0.04 + 0.002, rel=0.02)
    assert res["overall"] == "pass" and res["verdict"][0]["text"].startswith("50 mA")


def test_calibration_corrects_the_reading():
    probes.set_calibration("pico-ta189", 1.1)
    assert evaluate(capture(0.05))["results"][0]["value"] == pytest.approx(0.05 / 1.1, rel=0.01)
    with pytest.raises(ValueError, match="not believable"):
        probes.set_calibration("pico-ta189", 10)


def test_warnings_for_clipping_and_wrong_probe():
    assert any("off the scope's range" in w for w in evaluate(capture(0.05, clip=True))["warnings"])
    seq = GOOD.replace('range: "=top"', 'range: "=top", needs_dc: true')
    seq = sequence.parse(seq)
    res = sequence.evaluate(seq, capture(0.05), {"top": 0.1}, {"a": {"channel": 1, "probe": "hioki-9675"}}, probes.load())
    assert any("cannot see direct current" in w for w in res["warnings"])


def test_parameters_are_checked():
    seq = sequence.parse(GOOD)
    with pytest.raises(SequenceError, match="must be a number"):
        sequence.param_values(seq, {"top": "abc"})
    with pytest.raises(SequenceError, match="no setting called"):
        sequence.param_values(seq, {"nope": 1})


def test_recording_round_trip_and_rubbish():
    captures, info = unpack(pack(capture(0.05), {"sequence": GOOD}))
    assert captures["main"].traces["ch1"].volts().mean() == pytest.approx(0.005, rel=0.01)
    assert info["sequence"] == GOOD
    with pytest.raises(ValueError, match="not a ScopeDeck recording"):
        unpack(b"hello")


def test_own_probe_is_saved_and_checked():
    probes.save({"name": "My clamp", "quantity": "current", "volts_per_unit": "0.01"})
    assert probes.load()["my-clamp"]["volts_per_unit"] == 0.01
    with pytest.raises(ValueError):
        probes.save({"name": "x", "quantity": "current", "volts_per_unit": 0})


@pytest.mark.parametrize("value, unit, text", [(0.0333, "A", "33.3 mA"), (0, "s", "0 s"), (1500, "V", "1.5 kV"),
                                               (0.336, "A²s", "0.336 A²s"), (999.96e-3, "A", "1 A"), (float("nan"), "A", "–")])
def test_fmt(value, unit, text):
    assert sequence.fmt(value, unit) == text
