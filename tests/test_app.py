# SPDX-License-Identifier: GPL-3.0-or-later
import http.client
import json
import threading
import time

import pytest

from scopedeck import app as web
from scopedeck import cli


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
    assert len(live["traces"]["1"]["codes"]) == 1200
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
