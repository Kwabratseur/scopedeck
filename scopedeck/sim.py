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
    "nothing": {},
    "known-current": {1: lambda t: np.full_like(t, 0.0333)},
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
        for n in range(1, 5):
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
        if line.endswith("?"):
            key = line[:-1]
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
