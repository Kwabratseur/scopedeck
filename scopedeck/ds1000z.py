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


def _s(key, group, label, cmd, kind, words="", options=None, unit="", low=None, high=None, hint=""):
    return dict(key=key, group=group, label=label, cmd=cmd, kind=kind, words=words,
                options=options, unit=unit, low=low, high=high, hint=hint)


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
            ("DUR", "Duration"), ("SHOL", "Setup/hold"), ("RS232", "RS232"), ("IIC", "I²C"), ("SPI", "SPI")),
       hint="The fields below belong to the edge trigger. Set up other types on the scope itself."),
    _s("trig.source", "trig", "Source", ":TRIG:EDG:SOUR", "choice", "channel mains line trigger source",
       _opt(("CHAN1", "CH1"), ("CHAN2", "CH2"), ("CHAN3", "CH3"), ("CHAN4", "CH4"), ("AC", "Mains"))),
    _s("trig.slope", "trig", "Edge", ":TRIG:EDG:SLOP", "choice", "rising falling either slope direction",
       _opt(("POS", "Rising"), ("NEG", "Falling"), ("RFAL", "Either"))),
    _s("trig.level", "trig", "Level", ":TRIG:EDG:LEV", "float", "threshold trigger level"),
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
        self._turn = 0

    # -- settings -----------------------------------------------------------

    @staticmethod
    def _parse(spec, text):
        kind = spec["kind"]
        if kind == "bool":
            return text.strip().upper() in ("1", "ON")
        if kind in ("float", "vscale", "tscale", "ratio"):
            return float(text)
        if kind == "intchoice":
            return int(float(text))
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
        if value not in allowed:
            raise ValueError(f"{spec['label']} must be one of {', '.join(map(str, allowed))}")
        return str(value)

    def get(self, key):
        spec = BY_KEY[key]
        value = self._parse(spec, self.link.query(spec["cmd"] + "?"))
        self.state[key] = value
        return value

    def set(self, key, value, readback=True):
        if key not in BY_KEY:
            raise ValueError(f"Unknown setting: {key}")
        spec = BY_KEY[key]
        with self.link.lock:
            self.link.write(f"{spec['cmd']} {self._format(spec, value)}")
            time.sleep(0.02)
            return self.get(key) if readback else value

    def refresh_group(self, group):
        with self.link.lock:
            for spec in SETTINGS:
                if spec["group"] == group:
                    self.get(spec["key"])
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
        source = str(self.state.get("trig.source", ""))
        if source.startswith("CHAN"):
            active.add(int(source[4:]))
        return active

    # -- control ------------------------------------------------------------

    def action(self, name):
        if name not in ACTIONS:
            raise ValueError(f"Unknown action: {name}")
        self.link.write(ACTIONS[name])

    def status(self):
        return self.link.query(":TRIG:STAT?").upper()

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
        return dict(codes=list(data), dt=pre["dt"], t0=pre["t0"], yinc=pre["yinc"], zero=pre["yorig"] + pre["yref"])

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
    def time_step(span: float) -> float:
        need = span / COLUMNS
        return next((t for t in TIME_STEPS if t >= need * 0.999), TIME_STEPS[-1])

    @staticmethod
    def memory_for(points: float, active: int) -> int:
        options = memory_options(active)
        return next((m for m in options[:4] if m >= points), options[3])
