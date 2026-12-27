# SPDX-License-Identifier: GPL-3.0-or-later
import numpy as np
import pytest

from scopedeck import decode, sim
from scopedeck.dsp import AnalysisError, Signal

RNG = np.random.default_rng(4)


def sig(levels, bit, dt, noise=0.08, invert=False):
    """Levels of one bit each, as a noisy 3.3 V signal."""
    x = np.arange(int(len(levels) * bit / dt)) * dt
    y = np.asarray(levels)[np.minimum((x / bit).astype(int), len(levels) - 1)] * 3.3
    return Signal(-0.001, dt, (3.3 - y if invert else y) + RNG.normal(0, noise, x.size))


def go(kind, signals, **settings):
    return decode.run(decode.clean({"kind": kind, **settings}), signals)


def values(lane, kind="data"):
    return [e["value"] for e in lane[1] if e["kind"] == kind]


TEXT = b"Hello, scope! \x00\xff\x55"


@pytest.mark.parametrize("baud,known", [(9600, True), (115200, False), (1_000_000, False), (12345, False)])
def test_uart(baud, known):
    s = sig([1] * 12 + sim.uart_bits(TEXT) + [1] * 12, 1 / baud, 1 / baud / 9.7)
    lane, = go("uart", {"ch1": s}, baud=baud if known else None)
    assert bytes(values(lane)) == TEXT
    assert f"{baud} baud" in lane[0] or not known and baud == 12345


@pytest.mark.parametrize("parity", ["even", "odd"])
def test_uart_parity_inverted_and_seven_bits(parity):
    bits = [1] * 9 + sim.uart_bits(b"parity", 7, parity) + [1] * 9
    lane, = go("uart", {"ch1": sig(bits, 1e-4, 1e-5, invert=True)}, bits=7, parity=parity, idle="low", baud=10000, show="text")
    assert "".join(e["text"] for e in lane[1]) == "parity" and all(e["kind"] == "data" for e in lane[1])
    wrong, = go("uart", {"ch1": sig(bits, 1e-4, 1e-5, invert=True)}, bits=7, parity="odd" if parity == "even" else "even",
                idle="low", baud=10000)
    assert all(e["kind"] == "error" and "parity" in e["text"] for e in wrong[1])


def test_uart_continues_when_the_recording_starts_halfway():
    bits = sim.uart_bits(b"xx")[6:] + [1] * 12 + sim.uart_bits(b"good")
    lane, = go("uart", {"ch1": sig(bits + [1] * 3, 1e-4, 1e-5)}, baud=10000)
    assert bytes(values(lane))[-4:] == b"good"


def test_i2c():
    scl, sda = sim.i2c_bits([(0x48, False, [0x01, 0xA5]), (0x48, True, [0x12, 0x34])])
    lane, = go("i2c", {"ch1": sig(scl, 1e-6, 1e-7), "ch2": sig(sda, 1e-6, 1e-7)})
    assert [e["text"] for e in lane[1]] == ["Start", "48 write", "01", "A5", "Repeated start", "48 read", "12",
                                          "34 no answer", "Stop"]


@pytest.mark.parametrize("select", [True, False])
def test_spi(select):
    clk, mosi, miso, cs = sim.spi_bits([[0x9F, 0x00, 0x00], [0x03]], [[0xFF, 0xEF, 0x40], [0x55]])
    s = {f"ch{i}": sig(v, 1e-6, 1.1e-7) for i, v in enumerate((clk, mosi, miso, cs), 1)}
    out, back = go("spi", s, miso="ch3", cs="ch4" if select else "")
    assert values(out) == [0x9F, 0, 0, 3] and values(back) == [0xFF, 0xEF, 0x40, 0x55]
    wide, = go("spi", s, cs="ch4", bits=24)
    assert values(wide) == [0x9F0000]


def test_too_few_points_is_explained():
    s = sig([1] * 9 + sim.uart_bits(b"abc") + [1] * 9, 1e-4, 6e-5, noise=0)
    with pytest.raises(AnalysisError, match="points per bit"):
        go("uart", {"ch1": s}, baud=10000)
    with pytest.raises(AnalysisError, match="CH2 is not shown"):
        go("i2c", {"ch1": s})


def test_quiet_line_gives_nothing():
    flat = Signal(0, 1e-6, np.full(5000, 3.3))
    assert go("uart", {"ch1": flat}, baud=9600)[0][1] == []
    assert go("i2c", {"ch1": flat, "ch2": flat})[0][1] == []
    assert go("spi", {"ch1": flat, "ch2": flat})[0][1] == []


@pytest.mark.parametrize("bad", [{"kind": "x"}, {"kind": "uart", "rx": "ch7"}, {"kind": "uart", "parity": "maybe"},
                                 {"kind": "uart", "baud": "nan"}, {"kind": "i2c", "sda": ""}])
def test_wrong_setups_are_refused(bad):
    with pytest.raises(ValueError):
        decode.clean(bad)
