# SPDX-License-Identifier: GPL-3.0-or-later
import socket
import threading
import time

import pytest

from scopedeck import ds1000z, link, runner, sequence
from scopedeck.link import LinkError


def run(bench, seq_id, params=None, wiring=None):
    scope, driver = bench
    r = runner.Run(driver, sequence.load_all()[0][seq_id], params, wiring, scope.play).start()
    end = time.monotonic() + 20
    while r.active and time.monotonic() < end:
        r.proceed()
        time.sleep(0.02)
    assert r.phase == "done", r.error
    return {m["id"]: m["value"] for m in r.result["results"]}, r


def test_every_setting_survives_a_round_trip(bench):
    _, driver = bench
    for spec in ds1000z.SETTINGS:
        if spec["kind"] == "pattern":
            assert driver.set(spec["key"], ["H", "L", "X", "H"]) == ["H", "L", "X", "H"]
        elif spec["kind"] == "int":
            assert driver.set(spec["key"], spec["high"] * 2) == spec["high"]
        elif spec["options"]:
            for option in spec["options"]:
                assert driver.set(spec["key"], option["value"]) == option["value"], spec["key"]
        else:
            assert driver.get(spec["key"]) is not None
    with pytest.raises(ValueError):
        driver.set("ch1.coupling", "DC; :STOP")
    with pytest.raises(ValueError):
        driver.set("ch1.offset", float("nan"))


def test_a_missing_option_does_not_end_the_connection(bench):
    scope, driver = bench
    del scope.s[":TRIGGER:RUNT:WLOWER"]  # the simulator then hangs up, as a scope would stay silent
    driver.set("trig.runt.when", "GRE")
    driver.set("trig.mode", "RUNT")
    driver.refresh_group("trig")
    assert driver.missing == {"trig.runt.lower"} and driver.state["trig.runt.high"] == 2


def test_trigger_channels_share_the_memory(bench):
    _, driver = bench
    driver.set("trig.mode", "SPI")
    driver.refresh_group("trig")
    assert driver.active_channels() == {1, 2, 3}


def test_long_memory_is_read_in_pieces(bench):
    _, driver = bench
    driver.set("ch2.on", False)
    driver.set("acq.memory", 1_200_000)
    seen = []
    cap = driver.record([1], progress=seen.append)
    assert cap.points == 1_200_000 and len(seen) == 5 and seen[-1] == 1
    assert cap.t0 == pytest.approx(-cap.span / 2)


def test_leakage_at_switch_on(bench):
    m, r = run(bench, "leakage-switch-on", {"range": 0.4})
    assert m["steady"] == pytest.approx((9**2 + 2**2 + 3**2) ** 0.5 * 1e-3, rel=0.03)
    assert m["t_half"] > m["t_one"] > 0
    assert r.result["overall"] == "warn" and not r.result["warnings"]
    # Same recording, other question: a 300 mA device has no problem with this.
    assert r.evaluate({**r.params, "idn": 0.3})["overall"] == "pass"


def test_heavy_leakage_must_trip(bench):
    scope, driver = bench
    seq = sequence.parse(sequence.load_all()[0]["leakage-switch-on"]["text"].replace("demo: leak-switch-on", "demo: leak-heavy"))
    r = runner.Run(driver, seq, {"range": 0.2}, None, scope.play).start()
    while r.active:
        r.proceed()
        time.sleep(0.02)
    assert r.result["overall"] == "fail"
    assert any("direct current" in v["text"] for v in r.result["verdict"])


def test_other_channel_and_probe_give_the_same_answer(bench):
    m, r = run(bench, "leakage-steady", None, {"leak": {"channel": 3, "probe": "lem-ctsr-03p"}})
    assert m["total"] == pytest.approx((12**2 + 3**2 + 2**2) ** 0.5 * 1e-3, rel=0.03)
    assert m["dc"] == pytest.approx(0.002, rel=0.05)


def test_supply_tests(bench):
    m, _ = run(bench, "supply-ripple")
    assert m["f"] == pytest.approx(65e3, rel=0.01)
    m, r = run(bench, "supply-startup")
    assert m["level"] == pytest.approx(5, rel=0.02) and r.result["overall"] == "fail"


def test_calibration_and_inrush(bench):
    assert run(bench, "probe-calibration")[0]["gain"] == pytest.approx(1, abs=0.01)
    m, _ = run(bench, "inrush-current")
    assert m["steady"] == pytest.approx(1.8, rel=0.05)


def test_wiring_mistakes(bench):
    _, driver = bench
    seq = sequence.load_all()[0]["leakage-steady"]
    with pytest.raises(ValueError, match="needs a current probe"):
        runner.Run(driver, seq, None, {"leak": {"probe": "passive-10x"}})
    r = runner.Run(driver, sequence.load_all()[0]["inrush-current"], None, {"current": {"probe": "hantek-cc65-20a"}}).start()
    r.join(5)
    assert r.phase == "failed" and "goes to 20 A" in r.error


def test_cancel_while_waiting(bench):
    scope, driver = bench
    scope.trigger_delay = 60
    r = runner.Run(driver, sequence.load_all()[0]["inrush-current"], None, None, scope.play).start()
    while r.phase != "armed":
        r.proceed()
        time.sleep(0.02)
    r.cancel()
    r.join(3)
    assert r.phase == "cancelled"


def test_saved_run_can_be_reopened(bench):
    _, r = run(bench, "leakage-switch-on", {"range": 0.4})
    again = runner.Run.restore(r.captures, r.info())
    assert again.result["results"][0]["value"] == r.result["results"][0]["value"]


def test_unknown_instrument_and_no_answer():
    server = socket.create_server(("127.0.0.1", 0))

    def reply():
        conn, _ = server.accept()
        conn.recv(100)
        conn.sendall(b"ACME,TOASTER,1,2\n")

    threading.Thread(target=reply, daemon=True).start()
    with pytest.raises(LinkError, match="not supported"):
        ds1000z.DS1000Z(link.SocketLink("127.0.0.1", server.getsockname()[1]))
    server.close()
    with pytest.raises(LinkError, match="No connection"):
        ds1000z.DS1000Z(link.SocketLink("127.0.0.1", 1))
