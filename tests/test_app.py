# SPDX-License-Identifier: GPL-3.0-or-later
import http.client
import json
import threading
import time

import numpy as np
import pytest

from scopedeck import app as web
from scopedeck import cli
from scopedeck.capture import Capture, Trace, pack


@pytest.fixture
def server():
    app, srv = web.serve(0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield app, srv.server_address[1]
    app.disconnect()
    srv.shutdown()
    srv.server_close()


def call(port, path, body=None, headers=None, raw=False):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    base = {"X-ScopeDeck": "1"} if body is not None else {}
    base.update(headers or {})
    data = None if body is None else body if isinstance(body, bytes) else json.dumps(body)
    conn.request("GET" if body is None else "POST", path, data, base)
    res = conn.getresponse()
    content = res.read()
    return res.status, content if raw else (json.loads(content) if content[:1] in b"{[" else content)


def test_other_websites_are_refused(server):
    _, port = server
    assert call(port, "/api/hello")[0] == 200
    assert call(port, "/api/hello", headers={"Host": "evil.example"})[0] == 403
    assert call(port, "/api/connect", {"demo": True}, {"X-ScopeDeck": ""})[0] == 403
    assert call(port, "/../app.py")[0] == 404
    assert call(port, "/%2e%2e/app.py")[0] == 404


def test_errors_are_messages(server):
    _, port = server
    status, data = call(port, "/api/live")
    assert status == 409 and "Connect a scope" in data["error"]
    status, data = call(port, "/api/connect", {"host": "not a host"})
    assert status == 400 and "IP address" in data["error"]


def test_whole_run_over_http(server):
    app, port = server
    assert call(port, "/api/connect", {"demo": True})[1]["model"] == "DS1054Z"
    app.sim.trigger_delay = 0.1
    live = call(port, "/api/live")[1]
    assert len(live["frame"]["traces"]["ch1"]["lo"]) == 1200
    assert call(port, "/api/set", {"key": "time.scale", "value": 0.01})[1]["state"]["time.scale"] == 0.01
    assert call(port, "/api/channel-probe", {"channel": 2, "probe": "lem-ctsr-03p"})[0] == 200
    call(port, "/api/run/start", {"id": "leakage-switch-on", "params": {"range": 0.4}})
    assert call(port, "/api/set", {"key": "time.scale", "value": 0.01})[0] == 409  # hands off during a test
    end = time.monotonic() + 20
    while (view := call(port, "/api/run")[1])["active"] or view["phase"] != "done":
        assert time.monotonic() < end and view["phase"] != "failed", view
        call(port, "/api/run/proceed", {})
        time.sleep(0.05)
    run = view["run"]
    details = call(port, f"/api/run/details?run={run}")[1]
    assert details["overall"] == "warn"
    assert call(port, f"/api/run/plot?run={run}&signal=clean&from=0&to=0.1")[1]["lo"]
    assert call(port, "/api/run/again", {"run": run, "params": {"idn": 0.3}})[1]["overall"] == "pass"
    report = call(port, f"/api/run/report?run={run}", raw=True)[1].decode()
    assert "<svg" in report and "Pico TA189" in report
    assert call(port, f"/api/run/csv?run={run}&plot=1", raw=True)[1].startswith(b"time (s),rms (A),dc (A)")
    blob = call(port, f"/api/run/recording?run={run}", raw=True)[1]
    assert call(port, "/api/run/open", blob)[1]["overall"] == "pass"
    assert call(port, "/api/screenshot", raw=True)[1].startswith(b"\x89PNG")


def test_own_sequences(server):
    _, port = server
    text = next(s for s in call(port, "/api/hello")[1]["sequences"] if s["id"] == "supply-ripple")["text"]
    text = text.replace("id: supply-ripple", "id: mine")
    assert call(port, "/api/sequences/save", {"text": text})[1]["id"] == "mine"
    assert any(s["id"] == "mine" and s["origin"] == "own" for s in call(port, "/api/hello")[1]["sequences"])
    assert call(port, "/api/sequences/save", {"text": "schema: 1"})[0] == 400
    call(port, "/api/sequences/delete", {"id": "mine"})
    assert not any(s["id"] == "mine" for s in call(port, "/api/hello")[1]["sequences"])


def test_command_line(tmp_path, capsys):
    assert cli.main(["run", "leakage-steady", "--demo", "--yes", "--json", "--out", str(tmp_path)]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["overall"] == "warn" and data["results"]["total"]["unit"] == "A"
    assert len(list(tmp_path.glob("leakage-steady-*"))) == 2
    assert cli.main(["run", "nope", "--demo"]) == 2


def wait_for_recording(port):
    end = time.monotonic() + 20
    while (view := call(port, "/api/recording")[1])["reader"]["active"]:
        assert time.monotonic() < end
        time.sleep(0.02)
    assert view["reader"]["phase"] == "done", view
    return view["info"]


def work(port, **parts):
    status, data = call(port, "/api/work", parts)
    assert status == 200, data
    return data["work"]


def test_recording_view(server):
    app, port = server
    call(port, "/api/connect", {"demo": True})
    app.sim.trigger_delay = 0.1
    assert call(port, "/api/recording/frame")[0] == 400
    work(port, maths={"m1": {"text": "rms(ch1, 20m)"}}, measures=[{"name": "mean", "sources": ["m1"]}],
         spectrum={"on": True, "source": "ch1"})
    call(port, "/api/recording/read", {"once": True})
    info = wait_for_recording(port)
    assert info["points"] == 120000 and set(info["channels"]) == {"ch1", "ch2"}
    frame = call(port, "/api/recording/frame?from=-0.02&to=0.02&bins=500")[1]
    assert set(frame["traces"]) == {"ch1", "ch2", "m1"} and len(frame["traces"]["ch1"]["lo"]) <= 500
    assert frame["measures"][0]["value"] == pytest.approx(0.0122, rel=0.05)
    assert frame["spectrum"]["peaks"][0][0] == pytest.approx(50, abs=3)
    assert "measures" not in call(port, "/api/recording/frame?light=1")[1]
    table = call(port, "/api/table?recorded=1&from=-0.001&to=0.001", raw=True)[1].decode().splitlines()
    assert table[0] == "time (s),CH1 (A),CH2 (V),M1 (A)" and len(table) > 3000
    blob = call(port, "/api/recording/file", raw=True)[1]
    app.bench.recording = None
    assert call(port, "/api/run/open", blob)[1]["info"]["points"] == 120000


def test_test_recording_in_the_recording_view(server):
    app, port = server
    call(port, "/api/connect", {"demo": True})
    call(port, "/api/run/start", {"id": "supply-ripple"})
    while (view := call(port, "/api/run")[1])["active"] or view["phase"] != "done":
        call(port, "/api/run/proceed", {})
        time.sleep(0.02)
    info = call(port, "/api/recording/run", {"run": view["run"]})[1]["info"]
    assert info["title"] == "Power supply ripple" and info["channels"]["ch1"]["unit"] == "V"


def test_decoding_over_http(server):
    _, port = server
    call(port, "/api/connect", {"demo": True})
    for scene, item, expected in (("uart", {"kind": "uart", "show": "text"}, "S"), ("i2c", {"kind": "i2c"}, "48 write"),
                                  ("spi", {"kind": "spi", "cs": "ch4"}, "9F")):
        call(port, "/api/demo", {"name": scene})
        work(port, decoders=[item])
        lane = call(port, "/api/live")[1]["frame"]["decoders"][0]
        assert not lane["problem"] and expected in [e["text"] for e in lane["lanes"][0]["events"]], (scene, lane)
        assert expected.encode() in call(port, "/api/decoded?index=0", raw=True)[1]


def test_live_statistics_and_references(server):
    app, port = server
    call(port, "/api/connect", {"demo": True})
    work(port, measures=[{"name": "rms", "sources": ["ch1"]}])
    for _ in range(4):
        row = call(port, "/api/live")[1]["frame"]["measures"][0]
    assert row["stats"]["count"] == 4 and row["stats"]["low"] <= row["value"] <= row["stats"]["high"]
    call(port, "/api/action", {"name": "stop"})
    call(port, "/api/live")
    before = call(port, "/api/live")[1]["frame"]["measures"][0]["stats"]["count"]
    assert call(port, "/api/live")[1]["frame"]["measures"][0]["stats"]["count"] == before  # the same screen counts once
    assert call(port, "/api/refs/save", {"ref": "r1", "source": "ch1"})[1]["refs"]["r1"]["label"] == "CH1"
    assert "r1" in call(port, "/api/live")[1]["frame"]["traces"]
    assert "r1" in web.App().bench.refs  # still there after a restart
    assert call(port, "/api/refs/delete", {"ref": "r1"})[1]["refs"] == {}


def test_choices_are_kept_and_checked(server):
    _, port = server
    assert call(port, "/api/work", {"maths": {"m1": {"text": "import os"}}})[0] == 400
    assert call(port, "/api/work", {"maths": {"m1": {"text": "m2 + 1"}, "m2": {"text": "ch1"}}})[0] == 400
    assert call(port, "/api/work", {"measures": [{"name": "rms", "sources": ["ch1", "ch2"]}]})[0] == 400
    kept = work(port, maths={"m2": {"text": "ch1 - ch2"}})
    assert web.App().bench.work == kept


def test_every_trigger_type_over_http(server):
    app, port = server
    call(port, "/api/connect", {"demo": True})
    settings = call(port, "/api/hello")[1]["settings"]
    modes = next(s for s in settings if s["key"] == "trig.mode")["options"]
    for mode in modes:
        state = call(port, "/api/set", {"key": "trig.mode", "value": mode["value"]})[1]["state"]
        used = [s for s in settings if s["when"].get("trig.mode") == [mode["value"]]]
        assert used and all(s["key"] in state for s in used if len(s["when"]) == 1), mode
    assert call(port, "/api/live")[1]["missing"] == []


@pytest.mark.parametrize("change", [{"dt": 0.0}, {"dt": float("nan")}, {"traces": {}}, {"traces": {"evil": None}}])
def test_damaged_recordings_are_refused(server, change):
    _, port = server
    good = {"t0": 0.0, "dt": 1e-6, "traces": {"ch1": Trace(np.zeros(100, np.uint8), 0.01, 127)}, "meta": {}}
    if "evil" in change.get("traces", {}):
        change = {"traces": {"evil": good["traces"]["ch1"]}}
    status, data = call(port, "/api/run/open", pack({"main": Capture(**{**good, **change})}, {"kind": "recording"}))
    assert status == 400 and data["error"].startswith("This recording")
