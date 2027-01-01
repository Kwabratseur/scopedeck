# SPDX-License-Identifier: GPL-3.0-or-later
"""Protocol decoders: they turn signals into bytes with a time.

DECODERS describes the inputs and settings of each protocol; the interface is built from it. A decoder
gets a Logic per connected input and its settings, and returns lanes: [(name, [event, ...])].
"""

import numpy as np

from .dsp import AnalysisError

MOST = 20_000  # events per decoder
STANDARD_BAUD = [300, 600, 1200, 2400, 4800, 9600, 14400, 19200, 28800, 31250, 38400, 57600, 74880, 115200, 230400,
                 250000, 460800, 500000, 921600, 1_000_000, 1_500_000, 2_000_000, 3_000_000]


class Logic:
    """A signal as high and low, with a dead band so noise makes no extra edges."""

    def __init__(self, sig, level=None):
        y, lo, hi = sig.y, float(sig.y.min()), float(sig.y.max())
        self.dt, self.begin, self.end = sig.dt, sig.t0, sig.t1
        size = hi - lo
        level = lo + size / 2 if level is None else level
        band = 0.1 * size
        self.edges = np.empty(0)
        if size <= 10 * sig.step or not lo < level < hi:  # does not switch in this part
            self.first = bool(y.mean() > level)
            return
        state = (y > level + band).astype(np.int8) - (y < level - band).astype(np.int8)
        known = np.flatnonzero(state)
        s = state[known]
        self.first = bool(s[0] == 1) if s.size else True
        self.edges = sig.t0 + known[np.flatnonzero(s[1:] != s[:-1]) + 1] * sig.dt

    def at(self, t):
        return self.first ^ (np.searchsorted(self.edges, t, side="right") % 2 == 1)

    def turns(self, high):
        """Times at which the signal becomes high (or low)."""
        return self.edges[(0 if self.first != high else 1):: 2]


def event(a, b, kind, text, value=None):
    return {"a": float(a), "b": float(b), "kind": kind, "text": text, "value": value}


def write(value, bits, show):
    if show == "dec":
        return str(value)
    if show == "bin":
        return format(value, f"0{bits}b")
    if show == "text" and bits <= 8:
        return chr(value) if 32 < value < 127 else {32: "␣", 10: "LF", 13: "CR", 9: "TAB", 0: "NUL"}.get(value, f"{value:02X}")
    return format(value, f"0{(bits + 3) // 4}X")


def _fine_enough(width, dt, what="bit"):
    if width < 3 * dt:
        raise AnalysisError(f"There are only {width / dt:.1f} points per {what}. Zoom in, or record with more memory.")


def bit_time(logic):
    """Duration of one bit, from the shortest pulses."""
    width = np.diff(logic.edges)
    if width.size < 6:
        raise AnalysisError("There are too few edges to find the bit rate.")
    bit = float(np.percentile(width, 2))
    for _ in range(4):  # let all short pulses vote
        n = np.round(width / bit)
        use = (n >= 1) & (n <= 10)
        bit = float(width[use].sum() / n[use].sum())
    return bit


def find_baud(logic):
    """Bit rate, rounded to a usual rate when one is near."""
    bit = bit_time(logic)
    near = min(STANDARD_BAUD, key=lambda b: abs(np.log(b * bit)))
    return near if abs(near * bit - 1) < 0.04 else int(round(1 / bit))


def uart(lines, p):
    rx = lines["rx"]
    baud = p["baud"] or find_baud(rx)
    bit, bits, parity = 1 / baud, int(p["bits"]), p["parity"]
    _fine_enough(bit, rx.dt)
    idle = p["idle"] == "high"
    starts = rx.turns(not idle)
    slots = 1 + bits + (parity != "none") + 1
    level = rx.at(starts[:, None] + (np.arange(slots) + 0.5) * bit) == idle
    order = 1 << np.arange(bits) if p["order"] == "lsb" else 1 << np.arange(bits)[::-1]
    out, free = [], -np.inf
    for t, row in zip(starts, level):
        if t < free or row[0]:
            continue
        end = t + slots * bit
        if end - 0.5 * bit > rx.end or len(out) >= MOST:
            break
        data = row[1: 1 + bits]
        value = int(data @ order)
        text, bad = write(value, bits, p["show"]), ""
        if parity != "none" and (data.sum() + row[1 + bits]) % 2 != (parity == "odd"):
            bad = "parity"
        if not row[-1]:
            bad = "no stop bit"
        out.append(event(t, end, "error" if bad else "data", f"{text} {bad}".strip(), value))
        free = end - 0.7 * bit
    return [(f"UART, {baud} baud", out)]


def i2c(lines, p):
    scl, sda = lines["scl"], lines["sda"]
    clocks = scl.turns(True)
    if clocks.size > 2:
        _fine_enough(float(np.median(np.diff(clocks))) / 2, scl.dt, "clock half")
    margin = 1.5 * max(scl.dt, sda.dt)
    held = lambda t: t[scl.at(t - margin) & scl.at(t + margin)]
    marks = [(t, "S") for t in held(sda.turns(False))] + [(t, "P") for t in held(sda.turns(True))]
    # Sample just after the clock rises, when data has been stable for half a clock.
    marks += zip(clocks, sda.at(clocks))
    marks.sort(key=lambda m: m[0])
    out, bits, inside, address = [], [], False, False
    width = float(np.median(np.diff(clocks))) if clocks.size > 2 else scl.dt
    for t, what in marks:
        if len(out) >= MOST:
            break
        if isinstance(what, str):
            if what == "S":
                out.append(event(t, t, "mark", "Repeated start" if inside else "Start"))
                inside, address = True, True
            else:
                out.append(event(t, t, "mark", "Stop"))
                inside = False
            bits = []
            continue
        if not inside:
            continue
        bits.append((t, bool(what)))
        if len(bits) < 9:
            continue
        value = sum(1 << (7 - i) for i, (_, b) in enumerate(bits[:8]) if b)
        refused = bits[8][1]
        tail = " no answer" if refused else ""
        a, b = bits[0][0] - width / 4, t + width / 2
        if address:
            text = f"{write(value >> 1, 7, p['show'] if p['show'] != 'text' else 'hex')} {'read' if value & 1 else 'write'}"
            out.append(event(a, b, "error" if refused else "address", text + tail, value >> 1))
        else:
            out.append(event(a, b, "data", write(value, 8, p["show"]) + tail, value))
        bits, address = [], False
    return [("I²C", out)]


def spi(lines, p):
    clk, cs = lines["clk"], lines.get("cs")
    if not any(k in lines for k in ("mosi", "miso")):
        raise AnalysisError("Choose at least one data line.")
    bits = int(p["bits"])
    times = clk.turns(p["edge"] == "rising")
    if times.size > 2:
        cycle = float(np.median(np.diff(times)))
        _fine_enough(cycle / 2, clk.dt, "clock half")
    else:
        cycle = clk.dt
    if cs is not None:
        active = cs.at(times) == (p["select"] == "high")
        # A word never crosses a moment at which the chip was released.
        group = np.searchsorted(cs.edges, times)
        times, group = times[active], group[active]
    else:
        group = np.concatenate(([0], np.cumsum(np.diff(times) > 2.5 * cycle))) if times.size else np.empty(0)
    order = 1 << np.arange(bits)[::-1] if p["order"] == "msb" else 1 << np.arange(bits)
    words = []
    for g in np.unique(group):
        t = times[group == g]
        words += [t[i: i + bits] for i in range(0, t.size - bits + 1, bits)]
        if len(words) >= MOST:
            break
    lanes = []
    for name in ("mosi", "miso"):
        if name in lines:
            out = [event(w[0] - cycle / 2, w[-1] + cycle / 2, "data", write(v, bits, p["show"]), v)
                   for w in words for v in [int(lines[name].at(w) @ order)]]
            lanes.append((f"SPI {name.upper()}", out))
    return lanes


def _choice(name, label, default, *options, hint=""):
    return {"id": name, "label": label, "default": default, "options": [{"value": v, "label": t} for v, t in options], "hint": hint}


_SHOW = _choice("show", "Show as", "hex", ("hex", "Hex"), ("text", "Text"), ("dec", "Decimal"), ("bin", "Binary"))
_LEVEL = {"id": "level", "label": "Switching level", "default": None, "unit": "V", "hint": "Empty: halfway between low and high."}

DECODERS = {
    "uart": {"name": "UART", "words": "rs232 serial rx tx ttl console", "func": uart,
             "inputs": [{"id": "rx", "label": "Data", "default": "ch1"}],
             "params": [
                 {"id": "baud", "label": "Bit rate", "default": None, "unit": "baud", "hint": "Empty: found from the signal."},
                 _choice("bits", "Data bits", 8, (5, "5"), (6, "6"), (7, "7"), (8, "8"), (9, "9")),
                 _choice("parity", "Parity", "none", ("none", "None"), ("even", "Even"), ("odd", "Odd")),
                 _choice("idle", "Rests", "high", ("high", "High"), ("low", "Low"), hint="Low for real RS232 levels."),
                 _choice("order", "First bit", "lsb", ("lsb", "Lowest"), ("msb", "Highest")), _SHOW, _LEVEL]},
    "i2c": {"name": "I²C", "words": "iic twi i2c smbus sda scl", "func": i2c,
            "inputs": [{"id": "scl", "label": "Clock (SCL)", "default": "ch1"}, {"id": "sda", "label": "Data (SDA)", "default": "ch2"}],
            "params": [_SHOW, _LEVEL]},
    "spi": {"name": "SPI", "words": "mosi miso sck clock flash", "func": spi,
            "inputs": [{"id": "clk", "label": "Clock", "default": "ch1"},
                       {"id": "mosi", "label": "To the chip (MOSI)", "default": "ch2", "optional": True},
                       {"id": "miso", "label": "From the chip (MISO)", "default": "", "optional": True},
                       {"id": "cs", "label": "Chip select", "default": "", "optional": True}],
            "params": [_choice("edge", "Read data at", "rising", ("rising", "Rising clock"), ("falling", "Falling clock"),
                               hint="Rising for modes 0 and 3, falling for modes 1 and 2."),
                       _choice("bits", "Bits per word", 8, *((n, str(n)) for n in (4, 8, 12, 16, 24, 32))),
                       _choice("order", "First bit", "msb", ("msb", "Highest"), ("lsb", "Lowest")),
                       _choice("select", "Chip selected when", "low", ("low", "Low"), ("high", "High")), _SHOW, _LEVEL]},
}


def clean(item):
    """A decoder setup with every field present and valid."""
    kind = DECODERS.get(item.get("kind"))
    if not kind:
        raise ValueError("Unknown protocol.")
    out = {"kind": item["kind"]}
    for spec in kind["inputs"]:
        value = item.get(spec["id"], spec["default"])
        if value and value not in SOURCES or not value and not spec.get("optional"):
            raise ValueError(f"{spec['label']}: choose a signal.")
        out[spec["id"]] = value or ""
    for spec in kind["params"]:
        value = item.get(spec["id"], spec["default"])
        if spec.get("options"):
            if value not in [o["value"] for o in spec["options"]]:
                raise ValueError(f"{spec['label']}: unknown choice.")
        elif value is not None:
            value = float(value)
            if not np.isfinite(value) or spec["id"] == "baud" and not 1 <= value <= 1e9:
                raise ValueError(f"{spec['label']}: enter a number.")
            value = int(value) if spec["id"] == "baud" else value
        out[spec["id"]] = value
    return out


SOURCES = [f"{kind}{n}" for kind in ("ch", "m", "r") for n in range(1, 5)]


def run(item, signals):
    """Lanes for a cleaned decoder setup."""
    kind = DECODERS[item["kind"]]
    lines = {}
    for spec in kind["inputs"]:
        source = item[spec["id"]]
        if not source:
            continue
        if source not in signals:
            raise AnalysisError(f"{spec['label']}: {source.upper()} is not shown.")
        lines[spec["id"]] = Logic(signals[source], item["level"])
    return kind["func"](lines, item)
