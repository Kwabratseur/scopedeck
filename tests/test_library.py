# SPDX-License-Identifier: GPL-3.0-or-later
"""Every bundled test on a simulated signal whose answer is known."""

import time

import pytest

from scopedeck import probes, report, runner, sequence
from scopedeck.sequence import SequenceError


def run(bench, seq_id, params=None, wiring=None, demo=None):
    scope, driver = bench
    scope.trigger_delay = 0.1
    seq = sequence.load_all()[0][seq_id]
    if demo:
        seq = {**seq, "steps": [{**s, "demo": demo} for s in seq["steps"]]}
    r = runner.Run(driver, seq, params, wiring, scope.play).start()
    end = time.monotonic() + 60
    while r.active and time.monotonic() < end:
        r.proceed()
        time.sleep(0.01)
    assert r.phase == "done", r.error
    return {m["id"]: m["value"] for m in r.result["results"]}, r.result, r


CASES = [
    ("probe-compensation", {}, {"late": 3.0, "error": 7.0}, "warn"),
    ("scope-check", {}, {"offset": 3e-4, "noise": 1.2e-4}, "pass"),
    ("probe-calibration-ac", {}, {"gain": 1.03, "error": 3.0}, None),
    ("power", {"factor": 230 / 12}, {"urms": 230, "real": 398.6, "pf": 0.783}, "info"),
    ("current-distortion", {}, {"h1": 0.1, "h3": 0.07, "thd": 83.1}, "warn"),
    ("voltage-dip", {}, {"before": 3.3, "low": 2.87}, "fail"),
    ("load-step", {}, {"dip": 7.0, "drop": pytest.approx(1.0, abs=0.15), "current": 1.1, "recovery": 0.9e-3}, "fail"),
    ("battery-cycle", {}, {"charge": 0.131, "awake": 1.5, "top": 0.3, "days": 364}, "info"),
    ("switching-delay", {}, {"delay": 7.2e-3, "bounce": 0.7e-3}, "pass"),
    ("contact-bounce", {}, {"count": 7, "bounce": 2.05e-3}, "pass"),
    ("signal-edge", {}, {"rise": 16e-9, "fall": 16e-9, "high": 3.3}, "fail"),
    ("pwm-check", {}, {"f": 20e3, "d": 50, "on": 25e-6}, "pass"),
    ("clock-check", {}, {"f": 1.00004e6, "off": 40, "d": 50}, "pass"),
    ("hum", {}, {"one": 0.006, "two": 0.002}, "info"),
    ("uart-check", {}, {"rate": 9600, "bad": 0}, "pass"),
    ("i2c-check", {}, {"clock": 100e3, "silent": 0, "high_c": 3.3}, "pass"),
]


@pytest.mark.parametrize("seq_id,params,want,overall", CASES, ids=[c[0] for c in CASES])
def test_known_answers(bench, seq_id, params, want, overall):
    got, res, r = run(bench, seq_id, params)
    for name, value in want.items():
        assert got[name] == (pytest.approx(value, rel=0.06, abs=1e-9) if isinstance(value, (float, int)) else value), (name, got)
    assert overall in (None, res["overall"]), res["verdict"]
    assert res["warnings"] == []
    assert seq_id and "<svg" in report.build(r)


def test_every_bundled_test_is_covered():
    older = {"leakage-switch-on", "leakage-steady", "inrush-current", "supply-ripple", "supply-startup", "probe-calibration"}
    found = sequence.load_all()[0]
    assert set(found) == older | {c[0] for c in CASES}
    assert all(seq["group"] for seq in found.values())


def verdicts(bench, seq_id, params=None, **more):
    return " ".join(v["text"] for v in run(bench, seq_id, params, **more)[1]["verdict"])


def test_wrong_signals_are_recognised(bench):
    assert "not at 115 kbaud" in verdicts(bench, "uart-check", {"baud": 115200})
    assert "no serial signal" in verdicts(bench, "uart-check", demo="nothing")
    assert "no PWM signal" in verdicts(bench, "pwm-check", demo="nothing")
    assert "instead of 30 %" in verdicts(bench, "pwm-check", {"want": 30})
    assert "no clock here" in verdicts(bench, "clock-check", demo="nothing")
    assert "ppm off" in verdicts(bench, "clock-check", {"slack": 30})
    assert "no message" in verdicts(bench, "i2c-check", demo="nothing")
    assert "stays above" in verdicts(bench, "voltage-dip", {"lowest": 2.5})
    assert "too small" in verdicts(bench, "probe-compensation", demo="nothing")
    assert "longer than your" in verdicts(bench, "contact-bounce", {"wait": 1e-3})


def test_decoded_bytes_are_in_the_result_and_the_report(bench):
    _, res, r = run(bench, "uart-check")
    text = "".join(e["text"] for e in res["decoded"][0]["lanes"][0]["events"])
    assert text.startswith("ScopeDeck␣says␣helloCRLF")
    assert "ScopeDeck" in report.build(r).replace("</span><span>", "")
    got, res, _ = run(bench, "i2c-check")
    assert got["answered"] >= 2
    assert "48 write" in [e["text"] for e in res["decoded"][0]["lanes"][0]["events"]]


def test_more_turns_through_the_clamp(bench):
    got, _, _ = run(bench, "probe-calibration-ac", {"known": 0.003, "turns": 10})
    assert got["gain"] == pytest.approx(1.03, rel=0.02)


def test_ac_error_until_calibrated_with_ac(bench):
    wiring = {"leak": {"probe": "hantek-cc65-20a"}}
    spread = lambda: next(m for m in run(bench, "leakage-steady", None, wiring)[1]["results"] if m["id"] == "total")["spread"]
    assert spread() > 0.03  # as the maker states
    probes.set_calibration("hantek-cc65-20a", 1.0)
    assert spread() > 0.03  # a calibration with direct current says nothing about alternating current
    probes.set_calibration("hantek-cc65-20a", 1.0, ac=True)
    assert spread() < 0.01


def test_screen_centre_gives_finer_steps(bench):
    scope, driver = bench
    run(bench, "voltage-dip")
    assert float(scope.s[":CHAN1:OFFS"]) == pytest.approx(-3.3) and float(scope.s[":CHAN1:SCAL"]) == pytest.approx(0.5)
    run(bench, "voltage-dip", {"nominal": 48, "lowest": 40})  # beyond the fine offset range: the scale follows
    assert float(scope.s[":CHAN1:SCAL"]) / 10 >= 0.5


@pytest.mark.parametrize("old,new,message", [
    ("kind: uart,", "kind: canbus,", "kind must be one of"),
    ("rx: line,", "rx: lin,", "no signal called 'lin'"),
    ("{count: bytes, kind: data", "{count: byts, kind: data", "no decoder called"),
    ("kind: data, label", "kind: dat, label", "kind must be one of"),
])
def test_mistakes_in_a_decoder(old, new, message):
    text = sequence.load_all()[0]["uart-check"]["text"]
    assert old in text
    with pytest.raises(SequenceError, match=message):
        sequence.parse(text.replace(old, new))
