# SPDX-License-Identifier: GPL-3.0-or-later
"""Command line: open the app, or run test sequences from scripts."""

import argparse
import json
import sys
import threading
import time
from pathlib import Path

from . import APP_NAME, __version__, ds1000z, probes, report, runner, sequence, sim
from .capture import pack
from .link import LinkError, SocketLink


def _pair(text):
    key, sep, value = text.partition("=")
    if not sep:
        raise argparse.ArgumentTypeError(f"expected name=value, got {text!r}")
    return key, value


def build_parser():
    p = argparse.ArgumentParser(prog="scopedeck", description=f"{APP_NAME} {__version__}: a clear front panel and "
                                                              "repeatable tests for network oscilloscopes.")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="command")
    ui = sub.add_parser("ui", help="open the app (this is also what happens without a command)")
    for q in (p, ui):
        q.add_argument("--port", type=int, default=8054, help="local port of the app")
        q.add_argument("--no-browser", action="store_true", help="only start the server and keep it running")
        q.add_argument("--tab", action="store_true", help="use a normal browser tab instead of an own window")
    sub.add_parser("list", help="list test sequences and probes")
    check = sub.add_parser("check", help="check a sequence file")
    check.add_argument("file", type=Path)
    run = sub.add_parser("run", help="run a test sequence")
    run.add_argument("sequence", help="id of a sequence, or a .yaml file")
    where = run.add_mutually_exclusive_group(required=True)
    where.add_argument("--host", help="IP address of the scope")
    where.add_argument("--demo", action="store_true", help="use the simulated scope")
    run.add_argument("--set", type=_pair, action="append", default=[], metavar="NAME=VALUE", help="change a setting of the test")
    run.add_argument("--probe", type=_pair, action="append", default=[], metavar="INPUT=PROBE")
    run.add_argument("--channel", type=_pair, action="append", default=[], metavar="INPUT=NUMBER")
    run.add_argument("--yes", action="store_true", help="do not wait for Enter between steps")
    run.add_argument("--json", action="store_true", help="print the results as JSON")
    run.add_argument("--out", type=Path, help="folder for the report and the recording")
    return p


def cmd_list():
    found, broken = sequence.load_all()
    print("Test sequences")
    for seq in found.values():
        print(f"  {seq['id']:<22}{seq['name']}")
        for name, item in seq["params"].items():
            print(f"      {name}={item['default']}  {item['label']}{', in ' + item['unit'] if item.get('unit') else ''}")
    for item in broken:
        print(f"  {item['file']}: {item['error']}", file=sys.stderr)
    print("Probes")
    for probe in probes.load().values():
        print(f"  {probe['id']:<22}{probe['name']}")
    return 0


def cmd_check(path):
    try:
        seq = sequence.parse(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"{path}: {exc}", file=sys.stderr)
        return 2
    print(f"{path}: fine ({seq['name']})")
    return 0


def cmd_run(args):
    say = lambda text: print(text, file=sys.stderr if args.json else sys.stdout, flush=True)
    simulator = None
    try:
        if args.sequence.endswith((".yaml", ".yml")):
            text = Path(args.sequence).read_text(encoding="utf-8")
            seq = {**sequence.parse(text), "text": text}
        else:
            found, _ = sequence.load_all()
            if args.sequence not in found:
                raise ValueError(f"There is no sequence called {args.sequence}. Try: scopedeck list")
            seq = found[args.sequence]
        wiring = {}
        for kind, pairs in (("probe", args.probe), ("channel", args.channel)):
            for name, value in pairs:
                if name not in seq["inputs"]:
                    raise ValueError(f"This sequence has no input called {name}. It has: {', '.join(seq['inputs'])}")
                wiring.setdefault(name, {})[kind] = value
        if args.demo:
            simulator, port, _ = sim.start()
            link = SocketLink("127.0.0.1", port)
        else:
            link = SocketLink(args.host)
        scope = ds1000z.DS1000Z(link)

        def scene(step, run):
            if simulator:
                simulator.play(step, run)

        run = runner.Run(scope, seq, dict(args.set), wiring, scene)
    except (OSError, ValueError, LinkError) as exc:
        print(exc, file=sys.stderr)
        return 2
    for text in seq["safety"]:
        say(f"Safety: {text}")
    run.start()
    shown = None
    try:
        while run.active:
            now = (run.phase, run.step)
            if now != shown:
                shown, view = now, run.view()
                if run.phase == "prompt":
                    say(view["do"])
                    if not args.yes:
                        say("Press Enter when ready.")
                        sys.stdin.readline()
                    run.proceed()
                elif run.phase == "armed":
                    say(view["armed"])
                elif run.phase == "reading":
                    say("Reading the recording.")
            time.sleep(0.05)
    except KeyboardInterrupt:
        run.cancel()
        run.join(5)
    if run.phase != "done":
        print(run.error or "Cancelled.", file=sys.stderr)
        return 2
    res = run.result
    if args.json:
        print(json.dumps(runner.json_safe({
            "sequence": seq["id"], "overall": res["overall"], "verdict": res["verdict"], "warnings": res["warnings"],
            "params": run.params, "wiring": run.wiring,
            "results": {r["id"]: {"value": r["value"], "unit": r["unit"], "spread": r["spread"]} for r in res["results"]}}),
            indent=2, ensure_ascii=False))
    else:
        for r in res["results"]:
            print(f"  {r['label']:<38}{r['text']:>12}{'  ± ' + r['spread_text'] if r['spread_text'] else ''}")
        for w in res["warnings"]:
            print(f"Check: {w}")
        for v in res["verdict"]:
            print(f"{report.WORDS[v['status']]}: {v['text']}")
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        stem = args.out / f"{seq['id']}-{time.strftime('%Y%m%d-%H%M%S')}"
        Path(f"{stem}.html").write_text(report.build(run), encoding="utf-8")
        Path(f"{stem}.npz").write_bytes(pack(run.captures, run.info()))
        say(f"Saved {stem}.html and {stem}.npz")
    return 1 if res["overall"] == "fail" else 0


def cmd_ui(args):
    from . import app as web
    from . import window

    app, server = web.serve(args.port)
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    if sys.stdout:
        print(f"{APP_NAME} runs at {url}", flush=True)
    if not args.no_browser:
        window.show(url, own_window=not args.tab)
    try:
        while True:
            time.sleep(1)
            busy = app.run and app.run.active
            gone = app.had_client and app.clients == 0 and time.monotonic() - app.last_seen > 15
            if gone and not busy and not args.no_browser:
                break
    except KeyboardInterrupt:
        pass
    app.disconnect()
    server.shutdown()
    return 0


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.command == "list":
        return cmd_list()
    if args.command == "check":
        return cmd_check(args.file)
    if args.command == "run":
        return cmd_run(args)
    return cmd_ui(args)
