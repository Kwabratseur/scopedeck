# SPDX-License-Identifier: GPL-3.0-or-later
"""Driver for the Rigol DS1000Z / MSO1000Z family (DS1054Z, DS1074Z, DS1104Z, ...).

Every control is described once in SETTINGS. The user interface, the search box and the
command line are all built from that table, so adding a control means adding one line.
"""

import math
import re
import time

import numpy as np

from .capture import Capture, Trace
from .link import LinkError

MANTISSAE = (1, 2, 5)
RATIOS = [0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50, 100, 200, 500, 1000]
COLUMNS, ROWS, CODES_PER_DIV = 12, 8, 25


def steps(low: float, high: float):
    out, exp = [], math.floor(math.log10(low))
    while True:
        for m in MANTISSAE:
            v = float(f"{m}e{exp}")
            if v > high * 1.0001:
                return out
            if v >= low * 0.9999:
                out.append(v)
        exp += 1


TIME_STEPS = steps(5e-9, 50)
VOLT_STEPS = steps(1e-3, 10)


def _opt(*pairs):
    return [{"value": value, "label": label} for value, label in pairs]


def _s(key, group, label, cmd, kind, words="", options=None, unit="", low=None, high=None, hint="",
       when=None, of=None, arg=""):
    """when: {key: values} for which the scope uses this setting. of: the setting that names the channel whose
    unit it has. arg: a fixed first argument of the command."""
    return dict(key=key, group=group, label=label, cmd=cmd, kind=kind, words=words,
                options=options, unit=unit, low=low, high=high, hint=hint, when=when or {}, of=of, arg=arg)


CHANNEL = [
    ("on", "Shown", "DISP", "bool", "enable display trace visible", None, "", None, None, ""),
    ("scale", "Scale per division", "SCAL", "vscale", "volts ampere vertical sensitivity gain range zoom amplitude", None, "/div", None, None, ""),
    ("offset", "Offset", "OFFS", "float", "vertical position shift move", None, "", None, None, ""),
    ("coupling", "Coupling", "COUP", "choice", "ac dc gnd ground block",
     _opt(("DC", "DC"), ("AC", "AC"), ("GND", "GND")), "", None, None,
     "AC removes the constant part of the signal."),
    ("bandwidth", "Bandwidth limit", "BWL", "choice", "20 mhz filter noise bandwidth limit bwl",
     _opt(("OFF", "Full"), ("20M", "20 MHz")), "", None, None,
     "20 MHz removes noise from slow signals."),
    ("ratio", "Probe ratio", "PROB", "ratio", "attenuation 1x 10x 100x probe", None, "×", None, None, ""),
    ("unit", "Unit", "UNIT", "choice", "ampere volt watt current clamp",
     _opt(("VOLT", "V"), ("AMP", "A"), ("WATT", "W"), ("UNKN", "none")), "", None, None, ""),
    ("invert", "Invert", "INV", "bool", "flip negative upside down", None, "", None, None, ""),
]

_SOURCES = _opt(*[(f"CHAN{n}", f"CH{n}") for n in range(1, 5)])
_EDGE = _opt(("POS", "Rising"), ("NEG", "Falling"))
_EITHER = _EDGE + _opt(("RFAL", "Either"))
_POLARITY = _opt(("POS", "Positive"), ("NEG", "Negative"))
_PULSES = _opt(("PGR", "Positive, longer than"), ("PLES", "Positive, shorter than"), ("PGL", "Positive, between"),
               ("NGR", "Negative, longer than"), ("NLES", "Negative, shorter than"), ("NGL", "Negative, between"))
_SLOPES = _opt(("PGR", "Rising, slower than"), ("PLES", "Rising, faster than"), ("PGL", "Rising, between"),
               ("NGR", "Falling, slower than"), ("NLES", "Falling, faster than"), ("NGL", "Falling, between"))
_LIMITS = _opt(("GRE", "Longer than"), ("LESS", "Shorter than"), ("GLES", "Between"))
_BAUD = (2400, 4800, 9600, 19200, 38400, 57600, 115200, 230400, 460800, 921600, 1000000)
_KNOB = "Set the level with the trigger knob on the scope: the programming guide lists no command for it."


def _trigger(mode, name, head, *rows):
    """The settings of one trigger type. A row is (key, label, command, kind, extra fields)."""
    out = []
    for key, label, cmd, kind, extra in rows:
        extra = dict(extra)
        when = {"trig.mode": [mode], **{f"trig.{name}.{k}": v for k, v in extra.pop("when", {}).items()}}
        if "of" in extra and not extra["of"].startswith("CHAN"):
            extra["of"] = f"trig.{name}.{extra['of']}"
        if kind == "time":
            kind, extra = "float", {"unit": "s", "low": 8e-9, "high": 10, **extra}
        out.append(_s(f"trig.{name}.{key}", "trig", label, f":TRIGGER:{head}:{cmd}", kind,
                      extra.pop("words", ""), when=when, **extra))
    return out


def _source(key="source", label="Source", cmd="SOURCE", **extra):
    return (key, label, cmd, "choice", {"options": _SOURCES, "words": "channel", **extra})


def _level(key="level", label="Level", cmd="LEVEL", of="source", **extra):
    return (key, label, cmd, "float", {"of": of, "words": "threshold", **extra})


_ONE = ["PGR", "PLES", "NGR", "NLES"]
_TWO = ["PGL", "NGL"]
TRIGGERS = [
    *_trigger("PULS", "pulse", "PULSE", _source(),
              ("when", "Trigger on a pulse", "WHEN", "choice", {"options": _PULSES, "words": "glitch spike width longer shorter"}),
              ("width", "Width", "WIDTH", "time", {"when": {"when": _ONE}}),
              ("lower", "Shortest", "LWIDTH", "time", {"when": {"when": _TWO}}),
              ("upper", "Longest", "UWIDTH", "time", {"when": {"when": _TWO}, "low": 16e-9}), _level()),
    *_trigger("RUNT", "runt", "RUNT", _source(),
              ("polarity", "Pulse", "POLARITY", "choice", {"options": _POLARITY, "words": "half incomplete logic error"}),
              ("when", "Width", "WHEN", "choice", {"options": _opt(("NONE", "Any")) + _LIMITS}),
              ("lower", "Longer than", "WLOWER", "time", {"when": {"when": ["GRE", "GLES"]}}),
              ("upper", "Shorter than", "WUPPER", "time", {"when": {"when": ["LESS", "GLES"]}}),
              _level("high", "High level", "ALEVEL", hint="A runt passes one level and turns back before the other."),
              _level("low", "Low level", "BLEVEL")),
    *_trigger("WIND", "window", "WINDOWS", _source(),
              ("slope", "Edge", "SLOPE", "choice", {"options": _EITHER}),
              ("when", "Trigger when the signal", "POSITION", "choice",
               {"options": _opt(("ENTER", "Enters"), ("EXIT", "Leaves"), ("TIM", "Stays inside")), "words": "range band tolerance"}),
              ("time", "For at least", "TIME", "time", {"when": {"when": ["TIM"]}}),
              _level("high", "High level", "ALEVEL"), _level("low", "Low level", "BLEVEL")),
    *_trigger("NEDG", "nth", "NEDGE", _source(),
              ("slope", "Edge", "SLOPE", "choice", {"options": _EDGE}),
              ("idle", "After a rest of", "IDLE", "time", {"low": 16e-9, "words": "burst idle"}),
              ("count", "Edge number", "EDGE", "int", {"low": 1, "high": 65535, "words": "burst count"}), _level()),
    *_trigger("SLOP", "slope", "SLOPE", _source(),
              ("when", "Trigger on a slope", "WHEN", "choice", {"options": _SLOPES, "words": "rise fall time slew"}),
              ("time", "Time", "TIME", "time", {"when": {"when": _ONE}}),
              ("lower", "Shortest", "TLOWER", "time", {"when": {"when": _TWO}}),
              ("upper", "Longest", "TUPPER", "time", {"when": {"when": _TWO}, "low": 16e-9}),
              _level("high", "High level", "ALEVEL", hint="The slope is timed between the two levels."),
              _level("low", "Low level", "BLEVEL"),
              ("knob", "Level knob moves", "WINDOW", "choice", {"options": _opt(("TA", "High"), ("TB", "Low"), ("TAB", "Both"))})),
    *_trigger("VID", "video", "VIDEO", _source(),
              ("polarity", "Sync", "POLARITY", "choice", {"options": _POLARITY}),
              ("standard", "Standard", "STANDARD", "choice",
               {"options": _opt(("PALS", "PAL/SECAM"), ("NTSC", "NTSC"), ("480P", "480p"), ("576P", "576p")), "words": "tv composite"}),
              ("when", "Trigger on", "MODE", "choice",
               {"options": _opt(("ALIN", "All lines"), ("LINE", "One line"), ("ODDF", "Odd field"), ("EVEN", "Even field"))}),
              ("line", "Line", "LINE", "int", {"low": 1, "high": 625, "when": {"when": ["LINE"]}}), _level()),
    *_trigger("PATT", "pattern", "PATTERN",
              ("pattern", "Channels must be", "PATTERN", "pattern",
               {"options": _opt(("H", "High"), ("L", "Low"), ("R", "Rising"), ("F", "Falling"), ("X", "Any")),
                "words": "logic and combination state"}),
              *[_level(f"level{n}", f"Level CH{n}", of=f"CHAN{n}", arg=f"CHAN{n}") for n in range(1, 5)]),
    *_trigger("DEL", "delay", "DELAY", _source("source", "From", "SA"),
              ("slope", "Edge", "SLOPA", "choice", {"options": _EDGE}), _source("source2", "To", "SB"),
              ("slope2", "Edge", "SLOPB", "choice", {"options": _EDGE}),
              ("when", "The time between is", "TYPE", "choice", {"options": _LIMITS + _opt(("GOUT", "Outside"))}),
              ("lower", "Shortest", "TLOWER", "time", {"when": {"when": ["GRE", "GLES", "GOUT"]}}),
              ("upper", "Longest", "TUPPER", "time", {"when": {"when": ["LESS", "GLES", "GOUT"]}, "low": 16e-9, "hint": _KNOB})),
    *_trigger("TIM", "timeout", "TIMEOUT", _source(),
              ("slope", "Edge", "SLOPE", "choice", {"options": _EITHER}),
              ("time", "No opposite edge for", "TIME", "time", {"low": 16e-9, "words": "stuck hang silence", "hint": _KNOB})),
    *_trigger("DUR", "duration", "DURATION", _source(),
              ("pattern", "Channels must be", "TYPE", "pattern",
               {"options": _opt(("H", "High"), ("L", "Low"), ("X", "Any")), "words": "logic state"}),
              ("when", "And stay so", "WHEN", "choice", {"options": _LIMITS}),
              ("lower", "Longer than", "TLOWER", "time", {"when": {"when": ["GRE", "GLES"]}}),
              ("upper", "Shorter than", "TUPPER", "time", {"when": {"when": ["LESS", "GLES"]}, "hint": _KNOB})),
    *_trigger("SHOL", "hold", "SHOLD", _source("data", "Data", "DSRC"), _source("clock", "Clock", "CSRC"),
              ("slope", "Clock edge", "SLOPE", "choice", {"options": _EDGE}),
              ("pattern", "Data is", "PATTERN", "choice", {"options": _opt(("H", "High"), ("L", "Low"))}),
              ("when", "Too short is the", "TYPE", "choice",
               {"options": _opt(("SET", "Setup time"), ("HOL", "Hold time"), ("SETHOL", "Either")), "words": "violation"}),
              ("setup", "Setup time", "STIME", "time", {"high": 1, "when": {"when": ["SET", "SETHOL"]}}),
              ("hold", "Hold time", "HTIME", "time", {"high": 1, "when": {"when": ["HOL", "SETHOL"]}, "hint": _KNOB})),
    *_trigger("RS232", "uart", "RS232", _source(),
              ("when", "Trigger on", "WHEN", "choice",
               {"options": _opt(("STAR", "Start"), ("DATA", "Data"), ("PAR", "Parity error"), ("ERR", "Frame error")),
                "words": "serial tx rx"}),
              ("data", "Data", "DATA", "int", {"unit": "hex", "low": 0, "high": 255, "when": {"when": ["DATA"]}}),
              ("baud", "Bit rate", "BAUD", "choice",
               {"options": _opt(*[(str(b), str(b)) for b in _BAUD], ("USER", "Other"))}),
              ("other", "Other bit rate", "BUSER", "int", {"low": 110, "high": 20000000, "unit": "baud", "when": {"baud": ["USER"]}}),
              ("bits", "Data bits", "WIDTH", "choice", {"options": _opt(*[(b, b) for b in "5678"])}),
              ("parity", "Parity", "PARITY", "choice",
               {"options": _opt(("NONE", "None"), ("EVEN", "Even"), ("ODD", "Odd")), "when": {"when": ["ERR", "PAR"]}}),
              ("stop", "Stop bits", "STOP", "choice", {"options": _opt(("1", "1"), ("2", "2")), "when": {"when": ["ERR"]}}), _level()),
    *_trigger("IIC", "i2c", "IIC", _source("clock", "Clock (SCL)", "SCL"), _source("data", "Data (SDA)", "SDA"),
              ("when", "Trigger on", "WHEN", "choice",
               {"options": _opt(("STAR", "Start"), ("REST", "Repeated start"), ("STOP", "Stop"), ("NACK", "No answer"),
                                ("ADDR", "Address"), ("DATA", "Data"), ("ADAT", "Address and data")), "words": "i2c twi"}),
              ("bits", "Address bits", "AWIDTH", "choice",
               {"options": _opt(("7", "7"), ("8", "8"), ("10", "10")), "when": {"when": ["ADDR", "ADAT"]}}),
              ("address", "Address", "ADDRESS", "int", {"unit": "hex", "low": 0, "high": 1023, "when": {"when": ["ADDR", "ADAT"]}}),
              ("direction", "Direction", "DIRECTION", "choice",
               {"options": _opt(("READ", "Read"), ("WRIT", "Write"), ("RWR", "Either")),
                "when": {"when": ["ADDR", "ADAT"], "bits": ["7", "10"]}}),
              ("value", "Data", "DATA", "int", {"unit": "hex", "low": 0, "high": 2 ** 40 - 1, "when": {"when": ["DATA", "ADAT"]}}),
              _level("level", "Clock level", "CLEVEL", of="clock"), _level("level2", "Data level", "DLEVEL", of="data")),
    *_trigger("SPI", "spi", "SPI", _source("clock", "Clock", "SCL"), _source("data", "Data", "SDA"),
              ("slope", "Data is read at", "SLOPE", "choice", {"options": _EDGE}),
              ("when", "A message starts", "WHEN", "choice",
               {"options": _opt(("CS", "With chip select"), ("TIM", "After a pause")), "words": "mosi miso"}),
              _source("select", "Chip select", "CS", when={"when": ["CS"]}),
              ("active", "Chip select is active", "MODE", "choice",
               {"options": _opt(("LOW", "Low"), ("HIGH", "High")), "when": {"when": ["CS"]}}),
              ("pause", "Pause", "TIMEOUT", "time", {"low": 100e-9, "high": 1, "when": {"when": ["TIM"]}}),
              ("bits", "Bits", "WIDTH", "int", {"low": 4, "high": 32}),
              ("value", "Data", "DATA", "int", {"unit": "hex", "low": 0, "high": 2 ** 32 - 1}),
              _level("level", "Clock level", "CLEVEL", of="clock"), _level("level2", "Data level", "DLEVEL", of="data"),
              _level("level3", "Chip select level", "SLEVEL", of="select", when={"when": ["CS"]})),
]
_EDGE_ONLY = {"trig.mode": ["EDGE"]}

SETTINGS = [
    _s(f"ch{n}.{k}", f"ch{n}", label, f":CHAN{n}:{cmd}", kind, words, options, unit, low, high, hint)
    for n in range(1, 5)
    for (k, label, cmd, kind, words, options, unit, low, high, hint) in CHANNEL
] + [
    _s("time.scale", "time", "Time per division", ":TIM:MAIN:SCAL", "tscale", "horizontal timebase sweep speed zoom", unit="s/div"),
    _s("time.offset", "time", "Position", ":TIM:MAIN:OFFS", "float", "horizontal delay shift trigger position pretrigger", unit="s"),
    _s("time.mode", "time", "Mode", ":TIM:MODE", "choice", "xy roll yt lissajous",
       _opt(("MAIN", "Normal"), ("XY", "XY"), ("ROLL", "Roll"))),
    _s("trig.mode", "trig", "Type", ":TRIG:MODE", "choice", "edge pulse runt serial i2c spi uart trigger type",
       _opt(("EDGE", "Edge"), ("PULS", "Pulse"), ("RUNT", "Runt"), ("WIND", "Window"), ("NEDG", "Nth edge"),
            ("SLOP", "Slope"), ("VID", "Video"), ("PATT", "Pattern"), ("DEL", "Delay"), ("TIM", "Timeout"),
            ("DUR", "Duration"), ("SHOL", "Setup/hold"), ("RS232", "UART"), ("IIC", "I²C"), ("SPI", "SPI"))),
    _s("trig.source", "trig", "Source", ":TRIG:EDG:SOUR", "choice", "channel mains line trigger source",
       _opt(("CHAN1", "CH1"), ("CHAN2", "CH2"), ("CHAN3", "CH3"), ("CHAN4", "CH4"), ("AC", "Mains")), when=_EDGE_ONLY),
    _s("trig.slope", "trig", "Edge", ":TRIG:EDG:SLOP", "choice", "rising falling either slope direction",
       _EITHER, when=_EDGE_ONLY),
    _s("trig.level", "trig", "Level", ":TRIG:EDG:LEV", "float", "threshold trigger level", when=_EDGE_ONLY, of="trig.source"),
    *TRIGGERS,
    _s("trig.sweep", "trig", "Sweep", ":TRIG:SWE", "choice", "auto normal single sweep wait",
       _opt(("AUTO", "Auto"), ("NORM", "Normal"), ("SING", "Single")),
       hint="Auto keeps drawing without a trigger. Normal waits for one."),
    _s("trig.coupling", "trig", "Trigger coupling", ":TRIG:COUP", "choice", "hf reject lf reject noise trigger coupling",
       _opt(("DC", "DC"), ("AC", "AC"), ("LFR", "LF reject"), ("HFR", "HF reject"))),
    _s("trig.reject", "trig", "Noise reject", ":TRIG:NREJ", "bool", "hysteresis stable unstable jitter noise reject"),
    _s("trig.holdoff", "trig", "Holdoff", ":TRIG:HOLD", "float", "burst wait dead time holdoff", unit="s", low=16e-9, high=10),
    _s("acq.type", "acq", "Acquisition", ":ACQ:TYPE", "choice", "average peak detect high resolution hires noise acquisition",
       _opt(("NORM", "Normal"), ("AVER", "Average"), ("PEAK", "Peak"), ("HRES", "High res")),
       hint="Average needs a repeating signal. High res also works on a single shot."),
    _s("acq.averages", "acq", "Averages", ":ACQ:AVER", "intchoice", "number of averages count",
       _opt(*[(2 ** i, str(2 ** i)) for i in range(1, 11)])),
    _s("acq.memory", "acq", "Memory", ":ACQ:MDEP", "memory", "depth record length points samples deep memory"),
    _s("disp.type", "disp", "Draw as", ":DISP:TYPE", "choice", "vectors dots lines draw",
       _opt(("VECT", "Lines"), ("DOTS", "Dots"))),
    _s("disp.persist", "disp", "Persistence", ":DISP:GRAD:TIME", "choice", "afterglow glitch infinite persistence",
       _opt(("MIN", "Off"), ("0.1", "0.1 s"), ("0.5", "0.5 s"), ("1", "1 s"), ("5", "5 s"), ("10", "10 s"), ("INF", "Infinite")),
       hint="Changes the scope's own screen."),
    _s("disp.brightness", "disp", "Trace brightness", ":DISP:WBR", "float", "intensity brightness waveform", unit="%", low=0, high=100),
]
BY_KEY = {s["key"]: s for s in SETTINGS}
GROUPS = ["ch1", "ch2", "ch3", "ch4", "time", "trig", "acq", "disp"]
ACTIONS = {"run": ":RUN", "stop": ":STOP", "single": ":SING", "force": ":TFOR", "auto": ":AUT", "clear": ":CLE"}


def memory_options(active: int):
    base = {0: 12000, 1: 12000, 2: 6000}.get(active, 3000)
    return [base * 10 ** i for i in range(4)] + [base * 2000]


class DS1000Z:
    IDN = re.compile(r"^RIGOL TECHNOLOGIES,(DS|MSO)1\d\d\dZ", re.I)
    settings = SETTINGS
    groups = GROUPS
    channels = [1, 2, 3, 4]

    def __init__(self, link):
        self.link = link
        self.idn = link.query("*IDN?")
        if not self.IDN.match(self.idn):
            raise LinkError(f"This instrument is not supported yet: {self.idn}")
        parts = self.idn.split(",")
        self.model, self.serial, self.firmware = parts[1], parts[2], parts[3]
        self.state = {}
        self.missing = set()  # settings this scope did not answer, for example an option it lacks
        self._turn = 0

    # -- settings -----------------------------------------------------------

    @staticmethod
    def _parse(spec, text):
        kind = spec["kind"]
        if kind == "bool":
            return text.strip().upper() in ("1", "ON")
        if kind in ("float", "vscale", "tscale", "ratio"):
            return float(text)
        if kind in ("intchoice", "int"):
            return int(float(text))
        if kind == "pattern":  # an MSO adds its digital inputs
            return [part.strip().upper() for part in text.split(",")][:4]
        if kind == "memory":
            return "AUTO" if text.upper().startswith("AUTO") else int(float(text))
        if spec["key"] == "disp.persist":
            up = text.upper()
            return "INF" if up.startswith("INF") else up if up == "MIN" else f"{float(text):g}"
        return text.strip().upper()

    @staticmethod
    def _format(spec, value):
        kind = spec["kind"]
        if kind == "bool":
            return "1" if value else "0"
        if kind == "memory" and str(value).upper() == "AUTO":
            return "AUTO"
        if kind == "int":
            return str(int(min(max(float(value), spec["low"]), spec["high"])))
        if kind in ("memory", "intchoice"):
            return str(int(value))
        if kind in ("float", "vscale", "tscale", "ratio"):
            number = float(value)
            if not math.isfinite(number):
                raise ValueError(f"{spec['label']} needs a number")
            if spec["low"] is not None:
                number = min(max(number, spec["low"]), spec["high"])
            return f"{number:.9g}"
        allowed = [o["value"] for o in spec["options"]]
        if kind == "pattern":
            if not isinstance(value, list) or len(value) != 4 or any(v not in allowed for v in value):
                raise ValueError(f"{spec['label']} needs four of {', '.join(allowed)}")
            return ",".join(value)
        if value not in allowed:
            raise ValueError(f"{spec['label']} must be one of {', '.join(map(str, allowed))}")
        return str(value)

    def get(self, key):
        spec = BY_KEY[key]
        value = self._parse(spec, self.link.query(spec["cmd"] + "?" + (" " + spec["arg"] if spec["arg"] else "")))
        self.state[key] = value
        return value

    def set(self, key, value, readback=True):
        if key not in BY_KEY:
            raise ValueError(f"Unknown setting: {key}")
        spec = BY_KEY[key]
        with self.link.lock:
            first = spec["arg"] + "," if spec["arg"] else ""
            self.link.write(f"{spec['cmd']} {first}{self._format(spec, value)}")
            time.sleep(0.02)
            return self.get(key) if readback else value

    def in_use(self, spec):
        """Whether the scope uses this setting now. The other trigger types stay as they are."""
        return all(self.state.get(key) in values for key, values in spec["when"].items())

    def _try(self, spec):
        """Read a setting. A detail this scope does not know must not end the connection."""
        try:
            self.get(spec["key"])
        except (LinkError, ValueError):
            if not spec["when"]:
                raise
            self.link.query("*IDN?")  # raises when the scope itself is gone
            self.missing.add(spec["key"])
            self.state.pop(spec["key"], None)

    def refresh_group(self, group):
        with self.link.lock:
            for spec in SETTINGS:
                if spec["group"] == group and self.in_use(spec) and spec["key"] not in self.missing:
                    self._try(spec)
            if group == "acq":
                self.state["acq.rate"] = float(self.link.query(":ACQ:SRAT?"))

    def refresh(self):
        for group in GROUPS:
            self.refresh_group(group)
        return self.state

    def refresh_next(self):
        """Refresh one group per call, so knobs turned on the scope show up within a second or two."""
        self.refresh_group(GROUPS[self._turn % len(GROUPS)])
        self._turn += 1

    def active_channels(self):
        """Channels that share the memory and the sample rate. The trigger source counts too."""
        active = {n for n in self.channels if self.state.get(f"ch{n}.on")}
        for spec in SETTINGS:
            source = self.state.get(spec["key"])
            if spec["group"] == "trig" and str(source).startswith("CHAN") and self.in_use(spec):
                active.add(int(source[4:]))
        return active

    # -- control ------------------------------------------------------------

    def action(self, name):
        if name not in ACTIONS:
            raise ValueError(f"Unknown action: {name}")
        self.link.write(ACTIONS[name])

    def status(self):
        return self.link.query(":TRIG:STAT?").upper()

    def wait_for_stop(self, cancelled=lambda: False, poll=0.05):
        """After :SINGle the scope may report STOP for a moment before it is armed."""
        begin, seen = time.monotonic(), False
        while True:
            if cancelled():
                raise InterruptedError
            if self.status() != "STOP":
                seen = True
            elif seen or time.monotonic() - begin > 1.5:
                return
            time.sleep(poll)

    # -- data ---------------------------------------------------------------

    def _preamble(self):
        v = [float(x) for x in self.link.query(":WAV:PRE?").split(",")]
        if len(v) != 10:
            raise LinkError("Unexpected answer to :WAV:PRE?")
        return dict(points=int(v[2]), dt=v[4], t0=v[5], yinc=v[7], yorig=v[8], yref=v[9])

    def screen(self, channel):
        """The trace as drawn on screen (up to 1200 points)."""
        with self.link.lock:
            self.link.write(f":WAV:SOUR CHAN{channel}")
            self.link.write(":WAV:MODE NORM")
            self.link.write(":WAV:FORM BYTE")
            self.link.write(":WAV:STAR 1")
            self.link.write(":WAV:STOP 1200")
            pre = self._preamble()
            data = self.link.query_block(":WAV:DATA?")
        ratio = self.state.get(f"ch{channel}.ratio", 1.0)
        return Capture(pre["t0"], pre["dt"], {f"ch{channel}": Trace(
            np.frombuffer(data, dtype=np.uint8), pre["yinc"] / ratio, pre["yorig"] + pre["yref"])})

    FINE_OFFSET, COARSE_SCALE = 2.0, 0.5  # volts at the BNC: larger shifts need at least this V/div
    CHUNK = 250_000  # most the scope returns per request in BYTE format

    def record(self, channels, progress=lambda f: None, cancelled=lambda: False) -> Capture:
        """Read the full memory of a stopped scope."""
        traces, t0, dt = {}, 0.0, 1.0
        with self.link.lock:
            if self.status() != "STOP":
                self.action("stop")
                time.sleep(0.2)
            for i, n in enumerate(channels):
                self.link.write(f":WAV:SOUR CHAN{n}")
                self.link.write(":WAV:MODE RAW")
                self.link.write(":WAV:FORM BYTE")
                pre = self._preamble()
                total, parts, have = pre["points"], [], 0
                if total <= 0:
                    raise LinkError("The scope has no recording in memory.")
                empty = 0
                while have < total:
                    if cancelled():
                        raise InterruptedError
                    self.link.write(f":WAV:STAR {have + 1}")
                    self.link.write(f":WAV:STOP {min(total, have + self.CHUNK)}")
                    part = self.link.query_block(":WAV:DATA?")
                    if not part:  # happens now and then right after a stop
                        empty += 1
                        if empty > 5:
                            raise LinkError("The scope returned no data for this channel.")
                        time.sleep(0.2)
                        continue
                    parts.append(part)
                    have += len(part)
                    progress((i + have / total) / len(channels))
                codes = np.frombuffer(b"".join(parts), dtype=np.uint8)[:total]
                ratio = self.get(f"ch{n}.ratio")
                gain = pre["yinc"] / ratio
                # Data sheet: 4 % below 10 mV/div, 3 % from there on (of full scale).
                error = 0.04 if gain * CODES_PER_DIV < 0.0099 else 0.03
                traces[f"ch{n}"] = Trace(codes, gain, pre["yorig"] + pre["yref"], error)
                t0, dt = pre["t0"], pre["dt"]
                span = total * dt
                if not (t0 <= 0 <= t0 + span):
                    centre = self.get("time.offset")
                    if centre - span / 2 <= 0 <= centre + span / 2:
                        t0 = centre - span / 2
        return Capture(t0, dt, traces, {"model": self.model, "serial": self.serial, "firmware": self.firmware})

    def screenshot(self) -> bytes:
        return self.link.query_block(":DISP:DATA? ON,OFF,PNG", timeout=20)

    # -- used by test sequences ---------------------------------------------

    @staticmethod
    def ratio_for(volts_per_unit: float) -> float:
        """Probe ratio that makes the scope read directly in the probe's unit."""
        return min(RATIOS, key=lambda r: abs(math.log(r * volts_per_unit)))

    @staticmethod
    def volts_step(full_scale: float) -> float:
        """Smallest V/div at the BNC that shows ± full_scale."""
        need = full_scale / (ROWS / 2)
        return next((v for v in VOLT_STEPS if v >= need * 0.999), VOLT_STEPS[-1])

    @staticmethod
    def sample_rate(active: int) -> float:
        """Highest samples per second with this many channels."""
        return 1e9 / {0: 1, 1: 1, 2: 2}.get(active, 4)

    @staticmethod
    def time_step(span: float) -> float:
        need = span / COLUMNS
        return next((t for t in TIME_STEPS if t >= need * 0.999), TIME_STEPS[-1])

    @staticmethod
    def memory_for(points: float, active: int) -> int:
        options = memory_options(active)
        return next((m for m in options[:4] if m >= points), options[3])
