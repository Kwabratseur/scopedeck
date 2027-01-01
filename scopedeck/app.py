# SPDX-License-Identifier: GPL-3.0-or-later
"""The local web server behind the user interface. It only listens on this computer."""

import hmac
import itertools
import json
import mimetypes
import re
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import numpy as np

from . import APP_NAME, __version__, bench, decode, ds1000z, dsp, maths, meters, paths, probes, report, runner, sequence, sim, spectrum
from .capture import pack, unpack
from .dsp import AnalysisError
from .link import LinkError, SocketLink, identify

KEEP_RUNS = 20
MAX_BODY = 200 * 1024 * 1024


class NotReady(Exception):
    """Something the user must do first."""


def local_networks():
    """This computer's own IPv4 addresses."""
    found = set()
    try:
        found.update(socket.gethostbyname_ex(socket.gethostname())[2])
    except OSError:
        pass
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("192.0.2.1", 9))  # sends nothing; only asks which interface would be used
            found.add(sock.getsockname()[0])
    except OSError:
        pass
    return [ip for ip in found if not ip.startswith("127.")]


def find_scopes():
    hosts = {ip.rsplit(".", 1)[0] + f".{i}" for ip in local_networks() for i in range(1, 255)}
    with ThreadPoolExecutor(64) as pool:
        answers = pool.map(lambda h: (h, identify(h)), sorted(hosts))
    return [{"host": h, "idn": idn, "supported": bool(ds1000z.DS1000Z.IDN.match(idn))} for h, idn in answers if idn]


class Reader:
    """Reads the scope's memory in the background."""

    def __init__(self, app, once):
        self.app, self.once, self.phase, self.progress, self.error = app, once, "waiting" if once else "reading", 0.0, None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._main, daemon=True)
        self._thread.start()

    @property
    def active(self):
        return self._thread.is_alive()

    def cancel(self):
        self._stop.set()

    def join(self, timeout=None):
        self._thread.join(timeout)

    def view(self):
        return {"phase": self.phase, "progress": self.progress, "error": self.error, "active": self.active}

    def _main(self):
        app, scope = self.app, self.app.scope
        try:
            if self.once:
                scope.action("single")
                scope.wait_for_stop(self._stop.is_set)
                self.phase = "reading"
            shown = [n for n in scope.channels if scope.state.get(f"ch{n}.on")]
            capture = scope.record(shown, progress=lambda f: setattr(self, "progress", f), cancelled=self._stop.is_set)
            app.bench.recording = bench.Recording(capture, app.scales(shown), time.strftime("Recorded at %H:%M:%S"))
            self.phase = "done"
        except InterruptedError:
            self.phase = "cancelled"
        except (LinkError, AnalysisError, ValueError) as exc:
            self.error, self.phase = str(exc), "failed"
        except Exception as exc:  # a bug must reach the screen, not vanish in a thread
            self.error, self.phase = f"Unexpected error: {type(exc).__name__}: {exc}", "failed"


class App:
    def __init__(self):
        self.scope = self.sim = self.sim_server = None
        self.host = None
        self.lock = threading.RLock()
        self.run, self.runs, self.ids = None, {}, itertools.count(1)
        self.clients, self.last_seen, self.had_client = 0, time.monotonic(), False
        self.prefs = {"host": "", "channel_probes": {}, **paths.load_json("settings.json", {})}
        self.bench, self.reader = bench.Bench(self.prefs.get("bench")), None

    # -- connection

    def connect(self, host=None, demo=False):
        self.disconnect()
        if demo:
            self.sim, port, self.sim_server = sim.start()
            link, self.host = SocketLink("127.0.0.1", port), "demo"
        else:
            name, _, port = str(host or "").strip().partition(":")
            if not re.fullmatch(r"[A-Za-z0-9.-]+", name) or (port and not port.isdigit()):
                raise ValueError("Enter the scope's IP address, for example 192.168.1.23.")
            link, self.host = SocketLink(name, int(port or 5555)), str(host).strip()
        try:
            scope = ds1000z.DS1000Z(link)
            scope.refresh()
        except Exception:
            link.close()
            self.disconnect()
            raise
        self.scope = scope
        if not demo:
            self.prefs["host"] = self.host
            paths.save_json("settings.json", self.prefs)
        return self.connection()

    def disconnect(self):
        if self.reader and self.reader.active:
            self.reader.cancel()
            self.reader.join(5)
        if self.run and self.run.active:
            self.run.cancel()
            self.run.join(5)
        if self.scope:
            self.scope.link.close()
        if self.sim_server:
            self.sim_server.shutdown()
            self.sim_server.server_close()
        self.scope = self.sim = self.sim_server = self.host = None
        self.bench.live = {}
        self.bench.reset()

    def need_scope(self):
        if not self.scope:
            raise NotReady("Connect a scope first, or choose the demo.")
        return self.scope

    def need_free_scope(self):
        scope = self.need_scope()
        if self.run and self.run.active:
            raise NotReady("A test is running. Wait for it or cancel it first.")
        if self.reader and self.reader.active:
            raise NotReady("The memory of the scope is being read. Wait for it or cancel it first.")
        return scope

    def connection(self):
        s = self.scope
        return None if not s else {"host": self.host, "model": s.model, "serial": s.serial, "firmware": s.firmware,
                                   "demo": bool(self.sim)}

    # -- what the interface needs to draw itself

    def hello(self):
        found, broken = sequence.load_all()
        return {
            "app": APP_NAME, "version": __version__, "settings": ds1000z.SETTINGS,
            "volt_steps": ds1000z.VOLT_STEPS, "time_steps": ds1000z.TIME_STEPS, "ratios": ds1000z.RATIOS,
            "probes": list(probes.load().values()), "sequences": [self.describe(s) for s in found.values()],
            "broken": broken, "prefs": self.prefs, "connection": self.connection(),
            "folder": str(paths.user_dir()), "runs": [self.summary(i) for i in self.runs],
            "ops": {"signals": sorted(dsp.SIGNAL_OPS), "measure": sorted(dsp.MEASURE_OPS)},
            "work": self.bench.work, "refs": self.bench.ref_view(), "recording": self.recording_view(),
            "meters": [{"name": k, **{f: m[f] for f in ("label", "group", "words", "signals", "hint")}} for k, m in meters.METERS.items()],
            "decoders": {k: {f: d[f] for f in ("name", "words", "inputs", "params")} for k, d in decode.DECODERS.items()},
            "windows": [{"value": k, "label": v[0]} for k, v in spectrum.WINDOWS.items()],
            "formulas": [{"label": label, "text": text} for label, text in maths.PRESETS],
            "demos": [{"value": k, "label": v[0]} for k, v in sim.DEMOS.items()],
        }

    @staticmethod
    def describe(seq):
        return {**{k: seq.get(k) for k in ("id", "name", "group", "about", "safety", "inputs", "params", "steps", "origin", "text")},
                "analysis_params": sequence.analysis_params(seq)}

    def live(self, gate=None, selected="ch1", band=(None, None)):
        scope = self.need_scope()
        if self.run and self.run.active or self.reader and self.reader.active:
            return {"busy": True}
        with scope.link.lock:
            scope.refresh_next()
            status = scope.status()
            out = {"busy": False, "status": status, "state": scope.state, "frame": None, "demo": self.sim and self.sim.scene,
                   "missing": sorted(scope.missing), "memory_options": ds1000z.memory_options(len(scope.active_channels()))}
            screens = None
            if status != "WAIT":  # leave the scope alone while it waits for a trigger
                screens = {n: scope.screen(n) for n in scope.channels if scope.state.get(f"ch{n}.on")}
        if screens is not None:
            fresh = self.bench.set_live(screens, scope.state)
            out["frame"] = self.bench.frame(False, None, gate, selected, fresh=fresh, band=band)
        return out

    # -- analysis and recordings

    def set_work(self, work):
        self.prefs["bench"] = self.bench.set_work(work)
        paths.save_json("settings.json", self.prefs)
        return {"work": self.bench.work}

    def recording_view(self):
        rec = self.bench.recording
        return {"reader": self.reader.view() if self.reader else None, "info": rec.info() if rec else None}

    def read_memory(self, once):
        with self.lock:
            scope = self.need_free_scope()
            if not any(scope.state.get(f"ch{n}.on") for n in scope.channels):
                raise NotReady("Show at least one channel first.")
            self.reader = Reader(self, bool(once))
        return self.recording_view()

    def scales(self, channels):
        """How to turn BNC volts into the unit of each channel, with the probe's correction when it is known."""
        state, out, known = self.scope.state, {}, probes.load()
        for n in channels:
            key = f"ch{n}"
            ratio, unit = state[f"{key}.ratio"], state[f"{key}.unit"]
            item = {"factor": ratio, "unit": {"VOLT": "V", "AMP": "A", "WATT": "W"}.get(unit, ""), "label": key.upper(),
                    "scale": state[f"{key}.scale"], "offset": state[f"{key}.offset"]}
            probe = known.get(self.prefs["channel_probes"].get(str(n)))
            if probe and (unit == "AMP") == (probe["unit"] == "A") and ratio == self.scope.ratio_for(probe["volts_per_unit"]):
                item.update(factor=1 / probes.volts_per_unit(probe), label=f"{key.upper()}, {probe['name']}")
            out[key] = item
        return out

    def view_run(self, run_id, step=None):
        """Look at the raw recording of a test with all functions of the recording view."""
        run = self.get_run(run_id)
        capture = run.captures[step or next(iter(run.captures))]
        channels = {}
        for name, wire in run.wiring.items():
            probe = run.probes[wire["probe"]]
            channels[f"ch{wire['channel']}"] = {"factor": 1 / probes.volts_per_unit(probe), "unit": probe["unit"],
                                                "label": run.seq["inputs"][name]["label"]}
        self.bench.recording = bench.Recording(capture, channels, run.seq["name"])
        return self.recording_view()

    def save_recording(self):
        rec = self.bench.recording
        if not rec:
            raise ValueError("There is no recording yet.")
        return pack({"main": rec.capture}, {"kind": "recording", "title": rec.title, "channels": rec.channels})

    def show_demo(self, name):
        scope = self.need_free_scope()
        if not self.sim or name not in sim.DEMOS:
            raise ValueError("This only works on the simulated scope.")
        _, per_div, channels = sim.DEMOS[name]
        self.sim.scene, self.sim.route = name, {}
        with scope.link.lock:
            scope.action("run")
            scope.set("time.scale", per_div)
            scope.set("time.offset", 5 * per_div if name in ("uart", "i2c", "spi") else 0)
            for n in scope.channels:
                scope.set(f"ch{n}.on", n in channels)
                for key, value in {"ratio": 10, "offset": 0, **channels.get(n, {})}.items():
                    scope.set(f"ch{n}.{key}", value)
            scope.refresh()
        self.bench.reset()
        return {"state": scope.state}

    def set(self, key, value):
        scope = self.need_free_scope()
        if key == "acq.memory" and scope.status() == "STOP":
            raise NotReady("The memory depth can only change while the scope is running.")
        scope.set(key, value)
        group = ds1000z.BY_KEY[key]["group"]
        with scope.link.lock:
            scope.refresh_group(group)
            if group != "trig":
                scope.refresh_group("trig")
            if group != "acq":
                scope.refresh_group("acq")
        return {"state": scope.state}

    def channel_probe(self, channel, probe_id):
        scope = self.need_free_scope()
        channel = int(channel)
        probe = probes.load().get(probe_id)
        if channel not in scope.channels or not probe:
            raise ValueError("Unknown channel or probe.")
        ratio = scope.ratio_for(probe["volts_per_unit"])
        scope.set(f"ch{channel}.ratio", ratio)
        scope.set(f"ch{channel}.unit", "AMP" if probe["unit"] == "A" else "VOLT")
        if self.sim:
            self.sim.vpu[channel] = probe["volts_per_unit"]
        self.prefs["channel_probes"][str(channel)] = probe_id
        paths.save_json("settings.json", self.prefs)
        scope.refresh_group(f"ch{channel}")
        return {"state": scope.state, "prefs": self.prefs}

    def refs(self):
        self.prefs["bench"] = self.bench.work
        paths.save_json("settings.json", self.prefs)
        return {"work": self.bench.work, "refs": self.bench.ref_view()}

    # -- test runs

    def _demo_scene(self, step, run):
        if self.sim:
            self.sim.play(step, run)

    def start_run(self, seq_id, params, wiring):
        with self.lock:
            scope = self.need_free_scope()
            found, _ = sequence.load_all()
            if seq_id not in found:
                raise ValueError("This sequence no longer exists.")
            self.run = runner.Run(scope, found[seq_id], params, wiring, self._demo_scene)
            self.run.id = None
            self.run.start()
        return self.run_view()

    def _file(self, run):
        run.id = next(self.ids)
        self.runs[run.id] = run
        while len(self.runs) > KEEP_RUNS:
            del self.runs[min(self.runs)]

    def run_view(self):
        run = self.run
        if not run:
            return {"phase": "idle", "active": False}
        view = run.view()
        if run.phase == "done":
            with self.lock:
                if run.id is None:
                    self._file(run)
                    if self.sim:
                        self.sim.scene, self.sim.route = "bench", {}
            view["run"] = run.id
        return view

    def get_run(self, run_id) -> runner.Run:
        run = self.runs.get(int(run_id))
        if not run:
            raise ValueError("This result is no longer in memory.")
        return run

    def summary(self, run_id):
        run = self.get_run(run_id)
        head = next((r for r in run.result["results"] if r["value"] == r["value"]), None)
        return {"run": run_id, "sequence": run.seq["id"], "name": run.seq["name"], "overall": run.result["overall"],
                "headline": f"{head['label']} {head['text']}" if head else "", "started": run.started}

    def details(self, run_id):
        run = self.get_run(run_id)
        res = run.result
        ranges = [(s.t0, s.t1) for p in res["plots"] for s in [res["signals"][p["show"][0]]]]
        return {**self.summary(run_id), "results": res["results"], "verdict": res["verdict"],
                "warnings": res["warnings"], "plots": res["plots"], "decoded": res["decoded"], "params": run.params, "wiring": run.wiring,
                "from": min(a for a, _ in ranges), "to": max(b for _, b in ranges), "save": run.seq["save"],
                "sequence_view": self.describe(run.seq)}

    def plot(self, run_id, name, start, stop):
        signals = self.get_run(run_id).result["signals"]
        if name not in signals:
            raise ValueError("Unknown signal.")
        return dsp.envelope(signals[name], start, stop)

    def csv(self, run_id, index):
        res = self.get_run(run_id).result
        plot = res["plots"][int(index)]
        base = res["signals"][plot["show"][0]]
        if base.y.size > 2_000_000:
            raise ValueError("This signal has too many points for a table. Save the recording instead.")
        t = base.t0 + np.arange(base.y.size) * base.dt
        columns = [t] + [np.interp(t, s.t0 + np.arange(s.y.size) * s.dt, s.y, left=np.nan, right=np.nan)
                         for s in (res["signals"][n] for n in plot["show"])]
        head = ",".join(["time (s)"] + [f"{n} ({res['signals'][n].unit})" for n in plot["show"]])
        return head + "\n" + "\n".join(",".join(f"{v:.7g}" for v in row) for row in zip(*columns)) + "\n"

    def save_gain(self, run_id):
        run = self.get_run(run_id)
        if not run.seq["save"]:
            raise ValueError("This test does not calibrate anything.")
        gain = next(r["value"] for r in run.result["results"] if r["id"] == run.seq["save"]["probe_gain"])
        probe = run.probes[run.wiring[run.seq["save"]["input"]]["probe"]]
        # The run already used any earlier correction, so the new one stacks on top of it.
        earlier = (probe.get("calibration") or {}).get("gain", 1.0)
        probes.set_calibration(probe["id"], gain * earlier, run.seq["save"].get("ac", False))
        return {"probes": list(probes.load().values())}

    def open_recording(self, blob):
        captures, info = unpack(blob)
        if info.get("kind") == "recording":
            self.bench.recording = bench.Recording(next(iter(captures.values())), info.get("channels") or {},
                                                   info.get("title", "Recording"))
            return self.recording_view()
        run = runner.Run.restore(captures, info)
        self._file(run)
        return self.details(run.id)


POSTS = {
    "connect": lambda a, b: a.connect(b.get("host"), bool(b.get("demo"))),
    "disconnect": lambda a, b: a.disconnect(),
    "find": lambda a, b: {"scopes": find_scopes()},
    "set": lambda a, b: a.set(b["key"], b["value"]),
    "action": lambda a, b: a.need_free_scope().action(b["name"]),
    "channel-probe": lambda a, b: a.channel_probe(b["channel"], b["probe"]),
    "probes/save": lambda a, b: (probes.save(b), {"probes": list(probes.load().values())})[1],
    "probes/delete": lambda a, b: (probes.delete(b["id"]), {"probes": list(probes.load().values())})[1],
    "probes/uncalibrate": lambda a, b: (probes.set_calibration(b["id"], None), {"probes": list(probes.load().values())})[1],
    "sequences/check": lambda a, b: {"id": sequence.parse(b["text"])["id"]},
    "sequences/save": lambda a, b: {"id": sequence.save_own(b["text"])["id"], "hello": a.hello()},
    "sequences/delete": lambda a, b: (sequence.delete_own(b["id"]), {"hello": a.hello()})[1],
    "work": lambda a, b: a.set_work(b),
    "work/reset": lambda a, b: a.bench.reset(),
    "refs/save": lambda a, b: (a.bench.save_ref(b["ref"], b["source"], bool(b.get("recorded")), b.get("from"), b.get("to")), a.refs())[1],
    "refs/delete": lambda a, b: (a.bench.delete_ref(b["ref"]), a.refs())[1],
    "recording/read": lambda a, b: a.read_memory(b.get("once")),
    "recording/cancel": lambda a, b: a.reader and a.reader.cancel(),
    "recording/run": lambda a, b: a.view_run(b["run"], b.get("step")),
    "demo": lambda a, b: a.show_demo(b["name"]),
    "run/start": lambda a, b: a.start_run(b["id"], b.get("params"), b.get("wiring")),
    "run/proceed": lambda a, b: a.run and a.run.proceed(),
    "run/force": lambda a, b: a.run and a.run.force(),
    "run/cancel": lambda a, b: a.run and a.run.cancel(),
    "run/again": lambda a, b: (a.get_run(b["run"]).evaluate(b.get("params") or {}), a.details(int(b["run"])))[1],
    "run/save-gain": lambda a, b: a.save_gain(b["run"]),
}


def _slug(run):
    return f"{run.seq['id']}-{time.strftime('%Y%m%d-%H%M%S', time.localtime(run.started))}"


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = APP_NAME

    @property
    def app(self) -> App:
        return self.server.app

    def log_message(self, *args):
        pass

    def _send(self, code, body, kind, extra=()):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                                                    "img-src 'self' data: blob:; frame-ancestors 'none'")
        for key, value in extra:
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, value, code=200):
        self._send(code, json.dumps(runner.json_safe(value), ensure_ascii=False).encode(), "application/json")

    def _download(self, body, kind, name):
        self._send(200, body, kind, [("Content-Disposition", f'attachment; filename="{name}"')])

    def _local(self):
        """Refuse other websites: a page elsewhere must not be able to steer the scope."""
        host = (self.headers.get("Host") or "").lower()
        port = self.server.server_address[1]
        return any(hmac.compare_digest(host, h) for h in (f"127.0.0.1:{port}", f"localhost:{port}"))

    def _guard(self, action):
        try:
            action()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except NotReady as exc:
            self._json({"error": str(exc)}, 409)
        except (LinkError, AnalysisError) as exc:
            self._json({"error": str(exc), "link": isinstance(exc, LinkError)}, 502)
        except KeyError as exc:
            self._json({"error": f"Missing field: {exc}"}, 400)
        except (ValueError, IndexError, TypeError) as exc:
            self._json({"error": str(exc)}, 400)

    def do_GET(self):
        if not self._local():
            return self._send(403, b"Forbidden", "text/plain")
        self._guard(self._get)

    def _get(self):
        url = urlsplit(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        path, app = url.path, self.app
        if not path.startswith("/api/"):
            return self._static(path)
        name = path[5:]
        number = lambda k: float(q[k]) if q.get(k) else None
        pair = lambda a, b: (number(a), number(b)) if q.get(a) and q.get(b) else None
        if name == "hello":
            self._json(app.hello())
        elif name == "live":
            self._json(app.live(pair("ga", "gb"), q.get("selected", "ch1"), (number("fa"), number("fb"))))
        elif name == "recording":
            self._json(app.recording_view())
        elif name == "recording/frame":
            self._json(app.bench.frame(True, pair("from", "to"), pair("ga", "gb"), q.get("selected", "ch1"), number("bins") or 1100,
                                       bool(q.get("light")), band=(number("fa"), number("fb"))))
        elif name == "recording/file":
            self._download(app.save_recording(), "application/octet-stream", time.strftime("recording-%Y%m%d-%H%M%S.npz"))
        elif name == "table":
            self._download(app.bench.table(bool(q.get("recorded")), pair("from", "to")).encode(), "text/csv; charset=utf-8",
                           time.strftime("signals-%Y%m%d-%H%M%S.csv"))
        elif name == "decoded":
            self._download(app.bench.decoded_table(bool(q.get("recorded")), int(q["index"])).encode(), "text/csv; charset=utf-8",
                           time.strftime("decoded-%Y%m%d-%H%M%S.csv"))
        elif name == "run":
            self._json(app.run_view())
        elif name == "events":
            self._events()
        elif name == "screenshot":
            self._download(app.need_free_scope().screenshot(), "image/png", time.strftime("scope-%Y%m%d-%H%M%S.png"))
        elif name == "run/details":
            self._json(app.details(int(q["run"])))
        elif name == "run/plot":
            self._json(app.plot(q["run"], q["signal"], number("from"), number("to")))
        elif name == "run/csv":
            self._download(app.csv(q["run"], q["plot"]).encode(), "text/csv; charset=utf-8", _slug(app.get_run(q["run"])) + ".csv")
        elif name == "run/report":
            run = app.get_run(q["run"])
            self._download(report.build(run).encode(), "text/html; charset=utf-8", _slug(run) + ".html")
        elif name == "run/recording":
            run = app.get_run(q["run"])
            self._download(pack(run.captures, run.info()), "application/octet-stream", _slug(run) + ".npz")
        else:
            self._send(404, b"Not found", "text/plain")

    def _static(self, path):
        root = (paths.bundled() / "web").resolve()
        target = (root / (path.lstrip("/") or "index.html")).resolve()
        if root not in target.parents or not target.is_file():
            return self._send(404, b"Not found", "text/plain")
        kind = {".js": "text/javascript", ".woff2": "font/woff2", ".svg": "image/svg+xml"}.get(
            target.suffix, mimetypes.guess_type(target.name)[0] or "application/octet-stream")
        self._send(200, target.read_bytes(), kind + ("; charset=utf-8" if kind.startswith("text/") else ""))

    def _events(self):
        """An open connection that tells us the window still exists."""
        app = self.app
        self.close_connection = True
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        with app.lock:
            app.clients, app.had_client = app.clients + 1, True
        try:
            while True:
                self.wfile.write(b": here\n\n")
                self.wfile.flush()
                time.sleep(2)
        except OSError:
            pass
        finally:
            with app.lock:
                app.clients -= 1
                app.last_seen = time.monotonic()

    def do_POST(self):
        if not self._local() or self.headers.get("X-ScopeDeck") != "1":
            self.close_connection = True
            return self._send(403, b"Forbidden", "text/plain")
        self._guard(self._post)

    def _post(self):
        size = int(self.headers.get("Content-Length") or 0)
        if size > MAX_BODY:
            self.close_connection = True
            raise ValueError("This file is too large.")
        body = self.rfile.read(size)
        name = urlsplit(self.path).path[5:]
        if name == "run/open":
            return self._json(self.app.open_recording(body))
        if name not in POSTS:
            return self._send(404, b"Not found", "text/plain")
        data = json.loads(body or b"{}")
        if not isinstance(data, dict):
            raise ValueError("Expected an object.")
        self._json(POSTS[name](self.app, data) or {"ok": True})


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def serve(port=8054):
    app = App()
    try:
        server = Server(("127.0.0.1", port), Handler)
    except OSError:
        server = Server(("127.0.0.1", 0), Handler)
    server.app = app
    return app, server
