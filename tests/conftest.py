# SPDX-License-Identifier: GPL-3.0-or-later
import pytest

from scopedeck import ds1000z, link, sim


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOPEDECK_HOME", str(tmp_path / "home"))
    return tmp_path / "home"


@pytest.fixture
def bench():
    """A simulated scope and a driver connected to it."""
    scope, port, server = sim.start()
    scope.trigger_delay = 0.15
    driver = ds1000z.DS1000Z(link.SocketLink("127.0.0.1", port))
    driver.refresh()
    yield scope, driver
    driver.link.close()
    server.shutdown()
    server.server_close()
