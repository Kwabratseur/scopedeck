# SPDX-License-Identifier: GPL-3.0-or-later
"""A pretend DS1054Z that speaks SCPI over TCP, for trying the app and for the tests.

It models the settings, the trigger states, 8-bit clipping and probe noise. It is written from
the programming guide, so it shows that ScopeDeck is consistent, not that a real scope agrees.
"""

import socketserver
import struct
import threading
import time
import zlib

import numpy as np

TAU = 2 * np.pi


def _mains(t, rms, phase=0.0):
    return rms * np.sqrt(2) * np.sin(TAU * 50 * t + phase)


def _leak_switch_on(t):
    on = t >= 0
    steady = _mains(t, 0.009) + _mains(3 * t, 0.002)
    burst = 0.13 * np.exp(-np.clip(t, 0, None) / 0.018) * np.sin(TAU * 50 * t + 1.2)
    ring = 0.05 * np.exp(-np.clip(t, 0, None) / 0.002) * np.sin(TAU * 1200 * t)
    return on * (steady + burst + ring + 0.003)


def _leak_heavy(t):
    return (t >= 0) * (_mains(t, 0.045) + 0.008)


def _inrush(t):
    p = np.clip(t, 0, None)
    return (t >= 0) * (_mains(t, 1.8) + 38 * np.exp(-p / 0.02) * np.abs(np.sin(TAU * 50 * t)) ** 3
                       * np.sign(np.sin(TAU * 50 * t)))


def _ripple(t):
    saw = 2 * ((t * 65e3) % 1) - 1
    return 0.018 * saw + 0.006 * np.sin(TAU * 100 * t)


def _startup(t):
    p = np.clip(t, 0, None)
    return (t >= 0) * 5.0 * (1 - np.exp(-p / 0.0025) * (np.cos(TAU * 180 * p) + 0.35 * np.sin(TAU * 180 * p)))


def uart_bits(data, bits=8, parity="none"):
    """Line levels for bytes, one per bit."""
    out = []
    for byte in data:
        row = [byte >> i & 1 for i in range(bits)]
        check = [] if parity == "none" else [(sum(row) + (parity == "odd")) % 2]
        out += [0, *row, *check, 1]
    return out


def i2c_bits(transfers):
    """(SCL, SDA) levels, four per clock, for transfers (address, reading, bytes) with a repeated start between."""
    scl, sda = [1] * 40, [1] * 40

    def put(clock, data):
        scl.extend(clock)
        sda.extend(data)

    for number, (address, reading, data) in enumerate(transfers):
        if number:
            put((0, 0, 1, 1), (0, 1, 1, 1))
        put((1, 1, 0, 0), (0, 0, 0, 0))
        for i, byte in enumerate([address << 1 | reading, *data]):
            answer = int(reading and i == len(data))  # the last byte read is not acknowledged
            for bit in [byte >> k & 1 for k in range(7, -1, -1)] + [answer]:
                put((0, 1, 1, 0), (bit,) * 4)
    put((0, 1, 1, 1), (0, 0, 1, 1))
    return scl + [1] * 40, sda + [1] * 40


def spi_bits(out, back):
    """(clock, MOSI, MISO, chip select) levels, two per clock, for groups of bytes. Mode 0."""
    lines = [[0] * 30, [0] * 30, [0] * 30, [1] * 30]

    def put(*levels):
        for line, level in zip(lines, levels):
            line.extend(level)

    for sent, received in zip(out, back):
        put((0, 0), (0, 0), (0, 0), (0, 0))
        for a, b in zip(sent, received):
            for k in range(7, -1, -1):
                put((0, 1), (a >> k & 1,) * 2, (b >> k & 1,) * 2, (0, 0))
        put((0, 0), (0, 0), (0, 0), (0, 0))
        put((0,) * 30, (0,) * 30, (0,) * 30, (1,) * 30)
    return lines


def _digital(levels, rate, start, volts=3.3):
    """A line that repeats these levels, with edges that are not perfectly steep."""
    levels = np.asarray(levels, float)

    def func(t):
        x = (t - start) * rate
        i = np.floor(x).astype(np.int64)
        now, before = levels[i % levels.size], levels[(i - 1) % levels.size]
        return volts * (before + (now - before) * np.clip((x - i) * 12, 0, 1))

    return func


_UART = _digital([1] * 30 + uart_bits(b"ScopeDeck says hello\r\n") + [1] * 60, 9600, -30 / 9600)
_SCL, _SDA = (_digital(v, 400e3, -40 / 400e3) for v in i2c_bits([(0x48, False, [0x01]), (0x48, True, [0x0C, 0x80])]))
_CLK, _MOSI, _MISO, _CS = (_digital(v, 2e6, -30 / 2e6) for v in spi_bits(
    [[0x9F, 0, 0, 0], [0x03, 0x10, 0x00]], [[0xFF, 0xEF, 0x40, 0x18], [0xFF, 0xFF, 0xFF]]))


def _pwm(t):
    return 12 * (((t * 20e3) % 1) < 0.5 + 0.35 * np.sin(TAU * 50 * t))


def _compensation(t):
    """A 1 kHz, 3 V square wave through a probe that is adjusted 8 % too far."""
    x = (t * 1000) % 1
    high, since = x < 0.5, (x % 0.5) / 1000
    return 3.0 * high + np.where(high, 1, -1) * 0.24 * np.exp(-since / 80e-6)


def _dip(t):
    p = np.clip(t, 0, None)
    return 3.3 - (t >= 0) * 0.5 * np.exp(-p / 0.004) * (1 - np.exp(-(p + 1e-4) / 2e-4))


def _bounce(times, high, low):
    """A contact that starts at `high` and changes over at every time."""
    times = np.asarray(times)
    return lambda t: np.where(np.searchsorted(times, t, side="right") % 2 == 1, low, high).astype(float)


def _edge(t):
    """500 kHz with 20 ns edges that ring at 25 MHz."""
    x = (t * 500e3) % 1
    high, since = x < 0.5, (x % 0.5) / 500e3
    slope = np.clip(since / 20e-9, 0, 1)
    ring = (since > 20e-9) * 0.8 * np.exp(-(since - 20e-9) / 6e-8) * np.sin(TAU * 25e6 * (since - 20e-9))
    return np.where(high, 3.3 * slope + ring, 3.3 * (1 - slope) - ring)


def _battery(t):
    return (t >= 0) * (t < 1.5) * 0.08 + (t >= 0.5) * (t < 0.55) * 0.22


SCENES = {
    # per scene: channel -> function of time giving amperes or volts at the probe tip
    "bench": {1: lambda t: _mains(t, 0.012) + 0.002 * np.sin(TAU * 150 * t),
              2: lambda t: 1.5 * np.sign(np.sin(TAU * 200 * t)),
              3: _startup, 4: _ripple},
    "leak-switch-on": {1: _leak_switch_on},
    "leak-heavy": {1: _leak_heavy},
    "leak-steady": {1: lambda t: _mains(t, 0.012) + _mains(3 * t, 0.003) + 0.002},
    "inrush": {1: _inrush},
    "ripple": {1: _ripple},
    "startup": {1: _startup},
    "uart": {1: _UART},
    "i2c": {1: _SCL, 2: _SDA},
    "spi": {1: _CLK, 2: _MOSI, 3: _MISO, 4: _CS},
    "mains": {1: lambda t: _mains(t, 230) + _mains(5 * t, 4), 2: lambda t: _mains(t, 2.1, -0.6) + _mains(3 * t, 0.7, -1.2)},
    "pwm": {1: _pwm},
    "nothing": {},
    "known-alternating": {1: lambda t: _mains(t, 0.0309)},
    "compensation": {1: _compensation},
    "dip": {1: _dip},
    "load-step": {1: lambda t: 5 - (t >= 0) * (0.05 + 0.3 * np.exp(-np.clip(t, 0, None) / 5e-4)), 2: lambda t: 0.1 + (t >= 0) * 1.0},
    "battery": {1: _battery},
    "power": {1: lambda t: _mains(t, 12), 2: lambda t: _mains(t, 2.1, -0.6) + _mains(3 * t, 0.7, -1.2)},
    "distorted": {1: lambda t: _mains(t, 0.1) - _mains(3 * t, 0.07) + _mains(5 * t, 0.04) - _mains(7 * t, 0.02)},
    "relay": {1: lambda t: (t >= 0) * 3.3, 2: _bounce([7.2e-3, 7.35e-3, 7.6e-3, 7.7e-3, 7.9e-3], 0, 5)},
    "bounce": {1: _bounce([0, 3e-4, 5e-4, 1.1e-3, 1.2e-3, 2e-3, 2.05e-3], 3.3, 0)},
    "edge": {1: _edge},
    "pwm-steady": {1: lambda t: 3.3 * (((t * 20e3) % 1) < 0.5)},
    "clock": {1: lambda t: 1.65 + 1.65 * np.clip(8 * np.sin(TAU * 1.00004e6 * t), -1, 1)},
    "hum": {1: lambda t: _mains(t, 0.006) + _mains(2 * t, 0.002)},
    "known-current": {1: lambda t: np.full_like(t, 0.0333)},
}


# What the simulator offers in the interface: name and the settings that show it well.
_LOGIC = {"scale": 2.0, "unit": "VOLT"}
DEMOS = {
    "bench": ("Leakage and a square wave", 5e-3, {1: {"scale": 0.02, "unit": "AMP"}, 2: {"scale": 1.0, "unit": "VOLT"}}),
    "mains": ("Mains voltage and current", 5e-3, {1: {"scale": 100.0, "unit": "VOLT"}, 2: {"scale": 2.0, "unit": "AMP"}}),
    "pwm": ("PWM motor signal", 2e-3, {1: {"scale": 5.0, "unit": "VOLT"}}),
    "uart": ("UART, 9600 baud", 2e-3, {1: _LOGIC}),
    "i2c": ("I²C temperature sensor", 5e-5, {1: {**_LOGIC, "offset": 2.0}, 2: {**_LOGIC, "offset": -6.0}}),
    "spi": ("SPI flash memory", 5e-6, {n: {**_LOGIC, "offset": o} for n, o in zip((1, 2, 3, 4), (4.0, 0.0, -4.0, -8.0))}),
}

# Trigger details as the programming guide gives them after a reset.
_TRIGGERS = {
    "PULSE": "SOURCE CHAN1 WHEN PGR WIDTH 1e-6 UWIDTH 2e-6 LWIDTH 1e-6 LEVEL 0",
    "SLOPE": "SOURCE CHAN1 WHEN PGR TIME 1e-6 TUPPER 2e-6 TLOWER 1e-6 WINDOW TA ALEVEL 2 BLEVEL 0",
    "VIDEO": "SOURCE CHAN1 POLARITY POS MODE ALIN LINE 1 STANDARD NTSC LEVEL 0",
    "PATTERN": "PATTERN X,X,X,X",
    "DURATION": "SOURCE CHAN1 TYPE X,X,X,X WHEN GRE TUPPER 2e-6 TLOWER 1e-6",
    "TIMEOUT": "SOURCE CHAN1 SLOPE POS TIME 1.6e-8",
    "RUNT": "SOURCE CHAN1 POLARITY POS WHEN NONE WUPPER 2e-6 WLOWER 1e-6 ALEVEL 2 BLEVEL 0",
    "WINDOWS": "SOURCE CHAN1 SLOPE POS POSITION ENTER TIME 1e-6 ALEVEL 2 BLEVEL 0",
    "DELAY": "SA CHAN1 SLOPA POS SB CHAN2 SLOPB POS TYPE GRE TUPPER 2e-6 TLOWER 1e-6",
    "SHOLD": "DSRC CHAN1 CSRC CHAN2 SLOPE POS PATTERN H TYPE SET STIME 1e-6 HTIME 1e-6",
    "NEDGE": "SOURCE CHAN1 SLOPE POS IDLE 1e-6 EDGE 2 LEVEL 0",
    "RS232": "SOURCE CHAN1 WHEN STAR PARITY NONE STOP 1 DATA 90 WIDTH 8 BAUD 9600 BUSER 9600 LEVEL 0",
    "IIC": "SCL CHAN1 SDA CHAN2 WHEN STAR AWIDTH 7 ADDRESS 1 DIRECTION READ DATA 82 CLEVEL 0 DLEVEL 0",
    "SPI": "SCL CHAN1 SDA CHAN2 CS CHAN3 WHEN CS WIDTH 8 DATA 82 TIMEOUT 1e-6 SLOPE POS CLEVEL 0 DLEVEL 0 SLEVEL 0 MODE LOW",
}


def _png(width, height, rgb):
    def chunk(kind, data):
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    raw = (b"\0" + bytes(rgb) * width) * height
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


class SimScope:
    def __init__(self):
        self.s = {
            ":TIM:MAIN:SCAL": "5e-3", ":TIM:MAIN:OFFS": "0", ":TIM:MODE": "MAIN",
            ":TRIG:MODE": "EDGE", ":TRIG:EDG:SOUR": "CHAN1", ":TRIG:EDG:SLOP": "POS", ":TRIG:EDG:LEV": "0",
            ":TRIG:SWE": "AUTO", ":TRIG:COUP": "DC", ":TRIG:NREJ": "0", ":TRIG:HOLD": "1.6e-8",
            ":ACQ:TYPE": "NORM", ":ACQ:AVER": "2", ":ACQ:MDEP": "AUTO",
            ":DISP:TYPE": "VECT", ":DISP:GRAD:TIME": "MIN", ":DISP:WBR": "50",
            ":WAV:SOUR": "CHAN1", ":WAV:MODE": "NORM", ":WAV:FORM": "BYTE", ":WAV:STAR": "1", ":WAV:STOP": "1200",
        }
        for head, text in _TRIGGERS.items():
            words = text.split()
            self.s.update({f":TRIGGER:{head}:{k}": v for k, v in zip(words[::2], words[1::2])})
        for n in range(1, 5):
            self.s[f":TRIGGER:PATTERN:LEVEL CHAN{n}"] = "0"
            c = f":CHAN{n}:"
            self.s.update({c + "DISP": "1" if n < 3 else "0", c + "SCAL": "2e-2" if n == 1 else "1", c + "OFFS": "0",
                           c + "COUP": "DC", c + "BWL": "OFF", c + "PROB": "10", c + "UNIT": "AMP" if n == 1 else "VOLT",
                           c + "INV": "0"})
        self.vpu = {1: 0.1, 2: 0.1, 3: 0.1, 4: 0.1}  # volts at the BNC per ampere or volt
        self.noise = {1: 1.2e-4, 2: 2e-4, 3: 2e-4, 4: 2e-4}  # volts rms at the BNC
        self.drift = {1: 3e-4, 2: 0, 3: 0, 4: 0}
        self.scene, self.route = "bench", {}
        self.trigger_delay = 1.2
        self.run_state, self.armed_at, self.fired_at = "RUN", 0.0, 0.0
        self.record, self.seed = {}, 1
        self.lock = threading.RLock()

    def play(self, step, run):
        """Produce the signals a test step expects, on the channels the user chose."""
        self.scene = step.get("demo") or "bench"
        self.route = {w["channel"]: i for i, w in enumerate(run.wiring.values(), 1)}
        for w in run.wiring.values():
            self.vpu[w["channel"]] = run.probes[w["probe"]]["volts_per_unit"]

    # -- signals

    def _depth(self):
        if self.s[":ACQ:MDEP"] != "AUTO":
            return int(float(self.s[":ACQ:MDEP"]))
        return 120000

    def _span(self):
        return 12 * float(self.s[":TIM:MAIN:SCAL"])

    def _codes(self, n, points, t0, dt, phase=0.0):
        c = f":CHAN{n}:"
        t = t0 + np.arange(points) * dt
        func = SCENES[self.scene].get(self.route.get(n) if self.route else n)
        y = func(t + phase) if func else np.zeros(points)
        rng = np.random.default_rng(self.seed * 10 + n)
        volts = y * self.vpu[n] + self.drift[n] + rng.normal(0, self.noise[n], points)
        if self.s[c + "COUP"] == "AC":
            volts = volts - volts.mean()
        if self.s[c + "COUP"] == "GND":
            volts = np.zeros(points)
        if self.s[c + "INV"] == "1":
            volts = -volts
        yinc = float(self.s[c + "SCAL"]) / 25
        yorig = round(float(self.s[c + "OFFS"]) / yinc)
        codes = np.clip(np.round(volts * float(self.s[c + "PROB"]) / yinc) + yorig + 127, 0, 255)
        return codes.astype(np.uint8), yinc, yorig

    def _status(self):
        now = time.monotonic()
        if self.run_state == "ARMED":
            if now - self.armed_at < self.trigger_delay:
                return "WAIT"
            if now - self.armed_at < self.trigger_delay + min(self._span(), 1.0):
                return "TD"
            self._halt()
        if self.run_state == "STOP":
            return "STOP"
        return "AUTO" if self.s[":TRIG:SWE"] == "AUTO" and self.scene == "nothing" else "TD"

    def _halt(self):
        if self.run_state != "STOP":
            self.run_state = "STOP"
            self.seed += 1
            self.record = {}

    def _raw(self, n):
        if n not in self.record:
            depth = self._depth()
            dt = self._span() / depth
            t0 = float(self.s[":TIM:MAIN:OFFS"]) - self._span() / 2
            self.record[n] = (*self._codes(n, depth, t0, dt), t0, dt)
        return self.record[n]

    # -- protocol

    def handle(self, line):
        with self.lock:
            return self._handle(line)

    def _handle(self, line):
        line = line.strip()
        if line == "*IDN?":
            return b"RIGOL TECHNOLOGIES,DS1054Z,SIMULATED,00.04.05.SIM\n"
        if line.startswith(":DISP:DATA?"):
            return self._block(_png(800, 480, (12, 40, 48)))
        if "?" in line:
            key = line.replace("?", "")
            if key == ":TRIG:STAT":
                return self._status().encode() + b"\n"
            if key == ":ACQ:SRAT":
                return f"{self._depth() / self._span():.6e}\n".encode()
            if key in (":WAV:PRE", ":WAV:DATA"):
                return self._wave(key)
            if key.endswith((":SCAL", ":OFFS", ":PROB", ":LEV", ":HOLD")):
                return f"{float(self.s[key]):.6e}\n".encode()
            return (self.s[key] + "\n").encode()
        if line == ":RUN":
            self.run_state = "RUN"
        elif line == ":STOP":
            self._halt()
        elif line == ":SING":
            self.run_state, self.armed_at = "ARMED", time.monotonic()
            self.s[":TRIG:SWE"] = "SING"
        elif line == ":TFOR":
            if self.run_state == "ARMED":
                self.armed_at = time.monotonic() - self.trigger_delay
        elif line in (":AUT", ":CLE"):
            pass
        else:
            key, _, value = line.partition(" ")
            if key == ":TRIGGER:PATTERN:LEVEL":
                channel, _, value = value.partition(",")
                key += " " + channel
            if key not in self.s:
                raise KeyError(f"simulator does not know {line!r}")
            if key.endswith(":PROB"):  # like the real scope, V/div follows the ratio
                n = key[5]
                factor = float(value) / float(self.s[key])
                for part in ("SCAL", "OFFS"):
                    k = f":CHAN{n}:{part}"
                    self.s[k] = repr(float(self.s[k]) * factor)
            if key == ":ACQ:MDEP" and self.run_state == "STOP":
                return b""  # the real scope refuses this while stopped
            self.s[key] = value
        return b""

    @staticmethod
    def _block(data):
        return b"#9" + f"{len(data):09d}".encode() + data + b"\n"

    def _wave(self, key):
        n = int(self.s[":WAV:SOUR"][4:])
        if self.s[":WAV:MODE"] == "RAW":
            codes, yinc, yorig, t0, dt = self._raw(n)
        else:
            dt, t0 = self._span() / 1200, float(self.s[":TIM:MAIN:OFFS"]) - self._span() / 2
            if self.run_state == "RUN":
                self.seed += 1
            codes, yinc, yorig = self._codes(n, 1200, t0, dt)
        if key == ":WAV:PRE":
            return f"0,0,{len(codes)},1,{dt:.6e},{t0:.6e},0,{yinc:.6e},{yorig},127\n".encode()
        start, stop = int(self.s[":WAV:STAR"]), int(self.s[":WAV:STOP"])
        return self._block(codes[start - 1:min(stop, start - 1 + 250000)].tobytes())


class _Handler(socketserver.StreamRequestHandler):
    def handle(self):
        for raw in self.rfile:
            answer = self.server.scope.handle(raw.decode("ascii"))
            if answer:
                self.wfile.write(answer)


class _Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def start(port=0):
    """Start a simulated scope on this computer. Returns (scope, port, server)."""
    server = _Server(("127.0.0.1", port), _Handler)
    server.scope = SimScope()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server.scope, server.server_address[1], server
