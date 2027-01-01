# SPDX-License-Identifier: GPL-3.0-or-later
"""The test sequence format: read, check and evaluate. See docs/writing-sequences.md."""

import ast
import math
import operator
import re

import numpy as np
import yaml

from . import (
    blocks,  # noqa: F401, adds its measuring blocks
    decode,
    dsp,
    paths,
    probes,
    yamlish,
)
from .dsp import AnalysisError, Signal

SCHEMA = 1
STATUSES = ("pass", "info", "warn", "fail")
_ID = re.compile(r"[a-z][a-z0-9_]*\Z")


class SequenceError(ValueError):
    """A sequence file contains a mistake; the message says where."""


# -- expressions: "=idn * 2" ---------------------------------------------------

_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
_CMP = {ast.Gt: operator.gt, ast.GtE: operator.ge, ast.Lt: operator.lt, ast.LtE: operator.le,
        ast.Eq: operator.eq, ast.NotEq: operator.ne}
_FUNC = {"min": min, "max": max, "abs": abs, "sqrt": math.sqrt}


def names_in(text):
    try:
        tree = ast.parse(text.strip(), mode="eval")
    except SyntaxError:
        raise SequenceError(f"Cannot read the expression {text!r}") from None
    calls = {id(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
    return {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and id(n) not in calls}


def calculate(text, names):
    """Evaluate arithmetic, comparisons and and/or/not. Nothing else is possible, by design."""

    def ev(node):
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float, str)):
            return node.value
        if isinstance(node, ast.Name):
            if node.id not in names:
                raise SequenceError(f"Unknown name {node.id!r} in {text!r}")
            return names[node.id]
        if isinstance(node, ast.BinOp) and type(node.op) in _BIN:
            left, right = ev(node.left), ev(node.right)
            if isinstance(left, str) or isinstance(right, str):
                raise SequenceError(f"Cannot calculate with text in {text!r}")
            return _BIN[type(node.op)](left, right)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return -ev(node.operand)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            return not ev(node.operand)
        if isinstance(node, ast.BoolOp):
            values = (ev(v) for v in node.values)
            return all(values) if isinstance(node.op, ast.And) else any(values)
        if isinstance(node, ast.Compare):
            left = ev(node.left)
            for op, right in zip(node.ops, node.comparators):
                value = ev(right)
                if type(op) not in _CMP:
                    raise SequenceError(f"Cannot compare that way in {text!r}")
                if not _CMP[type(op)](left, value):
                    return False
                left = value
            return True
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNC and not node.keywords:
            return _FUNC[node.func.id](*[ev(a) for a in node.args])
        raise SequenceError(f"This is not allowed in an expression: {text!r}")

    try:
        return ev(ast.parse(text.strip(), mode="eval"))
    except SyntaxError:
        raise SequenceError(f"Cannot read the expression {text!r}") from None
    except ZeroDivisionError:
        raise AnalysisError(f"Division by zero in {text!r}") from None
    except TypeError:
        raise AnalysisError(f"Cannot work out {text!r} with these values") from None


def resolve(value, names):
    if isinstance(value, str) and value.startswith("="):
        return calculate(value[1:], names)
    return value


# -- numbers for people --------------------------------------------------------


def fmt(value, unit="", digits=3):
    if value is None or not math.isfinite(value):
        return "–"
    if unit in ("%", ""):
        return f"{value:.{digits}g}" + (f" {unit}" if unit else "")
    if value == 0 or "²" in unit:  # a prefix on a squared unit would be read wrongly
        return f"{value:.{digits}g} {unit}"
    for factor, prefix in ((1e9, "G"), (1e6, "M"), (1e3, "k"), (1, ""), (1e-3, "m"), (1e-6, "µ"), (1e-9, "n")):
        if abs(value) >= factor * 0.9995 or factor == 1e-9:
            number = value / factor
            text = f"{number:.{digits}g}"
            if "e" in text:
                text = f"{number:.0f}"
            return f"{text} {prefix}{unit}"


# -- reading and checking ------------------------------------------------------

_TOP = {"schema", "id", "name", "group", "about", "decode", "safety", "inputs", "params", "record", "steps", "signals", "measure",
        "verdict", "plots", "save"}
_INPUT = {"label", "quantity", "range", "center", "coupling", "bandwidth", "channel", "probe", "needs_dc"}
_PARAM = {"label", "unit", "default", "choices", "low", "high", "hint"}
_RECORD = {"span", "before", "points", "trigger"}
_TRIGGER = {"on", "level", "edge"}
EDGES = ("rising", "falling", "either")
_STEP = {"id", "do", "armed", "when", "range", "span", "before", "demo"}
_PLOT = {"title", "show", "behind", "lines"}
_VERDICT = {"if", "status", "say", "otherwise"}


def _need(cond, message):
    if not cond:
        raise SequenceError(message)


def _keys(where, item, allowed, required=()):
    _need(isinstance(item, dict), f"{where} must contain named fields")
    extra = set(map(str, item)) - set(allowed)
    _need(not extra, f"{where}: unknown field {', '.join(sorted(extra))}. Allowed: {', '.join(sorted(allowed))}")
    for key in required:
        _need(key in item, f"{where}: {key} is missing")


def _id(where, value):
    _need(isinstance(value, str) and _ID.match(value),
          f"{where}: {value!r} is not a usable name. Start with a letter; use a-z, 0-9 and _")


def _expr(where, value, known):
    if isinstance(value, str) and value.startswith("="):
        missing = names_in(value[1:]) - known
        _need(not missing, f"{where}: unknown name {', '.join(sorted(missing))}")


def parse(text: str) -> dict:
    try:
        raw = yamlish.load(text)
    except yaml.YAMLError as exc:
        raise SequenceError(f"This is not valid YAML: {exc}") from None
    _keys("The file", raw, _TOP, ("schema", "id", "name", "inputs", "record", "signals", "measure"))
    _need(raw["schema"] == SCHEMA, f"schema {raw['schema']} is not supported; this version reads schema {SCHEMA}")
    _need(isinstance(raw["id"], str) and re.fullmatch(r"[a-z0-9][a-z0-9-]*", raw["id"]),
          "id may contain only a-z, 0-9 and dashes")
    seq = {"about": "", "group": "", "decode": {}, "safety": [], "params": {}, "verdict": [], "plots": [], "save": None, **raw}
    seq["steps"] = raw.get("steps") or [{"id": "main"}]
    for key in ("inputs", "params", "signals", "measure", "decode"):
        _need(isinstance(seq[key], dict), f"{key} must contain named entries")
    _need(seq["inputs"], "inputs: at least one is needed")
    _need(len(seq["inputs"]) <= 4, "inputs: at most four")

    known = set()
    for name, item in seq["params"].items():
        where = f"params.{name}"
        _id(where, name)
        _keys(where, item, _PARAM, ("label", "default"))
        if item.get("choices"):
            _need(isinstance(item["choices"], list) and item["default"] in item["choices"],
                  f"{where}: default must be one of the choices")
        else:
            _need(isinstance(item["default"], (int, float)) and not isinstance(item["default"], bool),
                  f"{where}: default must be a number, or add choices")
        known.add(name)

    for i, (name, item) in enumerate(seq["inputs"].items()):
        where = f"inputs.{name}"
        _id(where, name)
        _need(name not in known, f"{where}: this name is already used")
        _keys(where, item, _INPUT, ("label", "quantity", "range"))
        _need(item["quantity"] in probes.UNITS, f"{where}: quantity must be current or voltage")
        item.setdefault("coupling", "DC")
        item.setdefault("bandwidth", "OFF")
        item.setdefault("channel", i + 1)
        item.setdefault("needs_dc", False)
        item.setdefault("probe", "passive-10x" if item["quantity"] == "voltage" else "pico-ta189")
        _need(item["coupling"] in ("DC", "AC"), f"{where}: coupling must be DC or AC")
        _need(item["bandwidth"] in ("OFF", "20M"), f"{where}: bandwidth must be 20M or OFF")
        _need(item["channel"] in (1, 2, 3, 4), f"{where}: channel must be 1 to 4")
        item.setdefault("center", 0)
        _expr(where + ".range", item["range"], known)
        _expr(where + ".center", item["center"], known)

    rec = seq["record"]
    _keys("record", rec, _RECORD, ("span",))
    rec.setdefault("before", 0)
    rec.setdefault("points", 1_200_000)
    for key in ("span", "before", "points"):
        _expr(f"record.{key}", rec[key], known)
    if rec.get("trigger"):
        _keys("record.trigger", rec["trigger"], _TRIGGER, ("on", "level"))
        rec["trigger"].setdefault("edge", "rising")
        _need(rec["trigger"]["on"] in seq["inputs"], "record.trigger.on must name one of the inputs")
        edge = rec["trigger"]["edge"]
        _expr("record.trigger.edge", edge, known)
        _need(edge in EDGES or str(edge).startswith("="), "record.trigger.edge must be rising, falling or either")
        _expr("record.trigger.level", rec["trigger"]["level"], known)

    seen = set()
    _need(isinstance(seq["steps"], list), "steps must be a list")
    for i, step in enumerate(seq["steps"]):
        where = f"steps[{i + 1}]"
        _keys(where, step, _STEP, ("id",))
        _id(where, step["id"])
        _need(step["id"] not in seen, f"{where}: id {step['id']} is used twice")
        seen.add(step["id"])
        step.setdefault("when", "trigger" if rec.get("trigger") else "now")
        _need(step["when"] in ("trigger", "now"), f"{where}: when must be trigger or now")
        _need(step["when"] == "now" or rec.get("trigger"), f"{where}: there is no record.trigger to wait for")
        for key in ("range", "span", "before"):
            if key in step:
                _expr(f"{where}.{key}", step[key], known)

    signals = {f"{s['id']}.{n}" for s in seq["steps"] for n in seq["inputs"]}
    if len(seq["steps"]) == 1:
        signals |= set(seq["inputs"])

    def check_block(where, item, func, label_keys):
        args, required = dsp.arguments(func)
        ins = dsp.inputs(func)
        _keys(where, item, args | set(ins) | {"op"} | label_keys, [*ins, *required])
        for key in ins:
            _need(item[key] in signals, f"{where}.{key}: there is no signal called {item[key]!r}. "
                                        f"Available here: {', '.join(sorted(signals))}")
        for key in args & set(item):
            _expr(f"{where}.{key}", item[key], known)

    for name, item in seq["signals"].items():
        where = f"signals.{name}"
        _id(where, name)
        _need(isinstance(item, dict) and item.get("op") in dsp.SIGNAL_OPS,
              f"{where}: op must be one of {', '.join(sorted(dsp.SIGNAL_OPS))}")
        _need(name not in signals, f"{where}: this name is already used")
        check_block(where, item, dsp.SIGNAL_OPS[item["op"]], {"label"})
        signals.add(name)

    for name, item in seq["decode"].items():
        where = f"decode.{name}"
        _id(where, name)
        _need(isinstance(item, dict) and item.get("kind") in decode.DECODERS,
              f"{where}: kind must be one of {', '.join(decode.DECODERS)}")
        kind = decode.DECODERS[item["kind"]]
        lines, settings = [f["id"] for f in kind["inputs"]], [f["id"] for f in kind["params"]]
        _keys(where, item, {"kind", "label", *lines, *settings}, [f["id"] for f in kind["inputs"] if not f.get("optional")])
        for key in lines:
            _need(key not in item or item[key] in signals, f"{where}.{key}: there is no signal called {item.get(key)!r}")
        for key in settings:
            _expr(f"{where}.{key}", item.get(key), known)
        if not any(str(item.get(key)).startswith("=") for key in settings):
            _decoder(where, item, {})

    for name, item in seq["measure"].items():
        where = f"measure.{name}"
        _id(where, name)
        _need(name not in known, f"{where}: this name is already used")
        _need(isinstance(item, dict), f"{where} must contain named fields")
        if "value" in item:
            _keys(where, item, {"value", "label", "unit"}, ("label",))
            _expr(where, "=" + str(item["value"]).lstrip("="), known)
        elif "count" in item:
            _keys(where, item, {"count", "kind", "equals", "label"}, ("label",))
            _need(item["count"] in seq["decode"], f"{where}.count: there is no decoder called {item['count']!r}")
            _need(item.get("kind") in (None, *EVENTS), f"{where}.kind must be one of {', '.join(EVENTS)}")
            _expr(f"{where}.equals", item.get("equals"), known)
        else:
            _need(item.get("op") in dsp.MEASURE_OPS,
                  f"{where}: op must be one of {', '.join(sorted(dsp.MEASURE_OPS))}")
            check_block(where, item, dsp.MEASURE_OPS[item["op"]][0], {"label", "from", "to", "optional"})
            for key in ("from", "to"):
                _expr(f"{where}.{key}", item.get(key), known)
        known.add(name)

    for i, item in enumerate(seq["verdict"]):
        where = f"verdict[{i + 1}]"
        _keys(where, item, _VERDICT, ("status", "say"))
        _need(item["status"] in STATUSES, f"{where}: status must be one of {', '.join(STATUSES)}")
        if "if" in item:
            _expr(where, "=" + str(item["if"]), known)
        for field in re.findall(r"{(\w+)}", item["say"]):
            _need(field in known, f"{where}: unknown name {{{field}}} in the text")

    for i, item in enumerate(seq["plots"]):
        where = f"plots[{i + 1}]"
        _keys(where, item, _PLOT, ("title", "show"))
        item["show"] = [item["show"]] if isinstance(item["show"], str) else item["show"]
        for name in [*item["show"], *([item["behind"]] if item.get("behind") else [])]:
            _need(name in signals, f"{where}: there is no signal called {name!r}")
        for line in item.setdefault("lines", []):
            _keys(f"{where}.lines", line, {"at", "label"}, ("at",))
            _expr(f"{where}.lines", line["at"], known)
    if not seq["plots"]:
        seq["plots"] = [{"title": n, "show": [n], "lines": []} for n in list(seq["signals"])[:2]]

    if seq["save"]:
        _keys("save", seq["save"], {"probe_gain", "input", "ac"}, ("probe_gain", "input"))
        _need(seq["save"]["input"] in seq["inputs"], "save.input must name one of the inputs")
        _need(seq["save"]["probe_gain"] in seq["measure"], "save.probe_gain must name a measurement")
    return seq


EVENTS = ("data", "address", "mark", "error")


def _decoder(where, item, names):
    """The settings of a decoder as decode.run wants them, with the signal names of this sequence."""
    kind = decode.DECODERS[item["kind"]]
    setup = {"kind": item["kind"]}
    for field in kind["inputs"]:
        setup[field["id"]] = decode.SOURCES[0] if field["id"] in item else ""
    for field in kind["params"]:
        if field["id"] in item:
            value = resolve(item[field["id"]], names)
            setup[field["id"]] = None if not field.get("options") and not value else value
    try:
        setup = decode.clean(setup)
    except (ValueError, TypeError) as exc:
        raise SequenceError(f"{where}: {exc}") from None
    return {**setup, **{f["id"]: item.get(f["id"], "") for f in kind["inputs"]}}


def load_all():
    """All sequences by id, plus a list of files that could not be read."""
    found, broken = {}, []
    for origin, folder in (("bundled", paths.bundled() / "data" / "sequences"), ("own", paths.user_sub("sequences"))):
        for path in sorted(folder.glob("*.yaml")):
            text = path.read_text(encoding="utf-8")
            try:
                seq = parse(text)
            except SequenceError as exc:
                broken.append({"file": path.name, "origin": origin, "error": str(exc), "text": text})
                continue
            seq.update(origin=origin, text=text, file=path.name)
            found[seq["id"]] = seq
    return found, broken


def save_own(text: str) -> dict:
    seq = parse(text)
    paths.write_text(paths.user_sub("sequences") / f"{seq['id']}.yaml", text)
    return seq


def analysis_params(seq):
    """Settings that only affect the calculation, so they can change after recording."""
    text = yaml.safe_dump([seq["signals"], seq["measure"], seq["verdict"], seq["plots"]], allow_unicode=True)
    return [name for name in seq["params"] if re.search(rf"\b{name}\b", " ".join(
        re.findall(r"=[^\n]*|if: [^\n]*|value: [^\n]*|{\w+}", text)))]


def delete_own(seq_id: str):
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", seq_id):
        raise ValueError("Unknown sequence")
    path = paths.user_sub("sequences") / f"{seq_id}.yaml"
    if path.exists():
        path.unlink()


def param_values(seq, given=None):
    """Fill in defaults and check what the user entered."""
    given, out = given or {}, {}
    unknown = set(given) - set(seq["params"])
    if unknown:
        raise SequenceError(f"This sequence has no setting called {', '.join(sorted(unknown))}")
    for name, item in seq["params"].items():
        value = given.get(name, item["default"])
        if item.get("choices"):
            match = next((c for c in item["choices"] if c == value or str(c) == str(value)), None)
            if match is None and isinstance(value, str):
                try:
                    match = next((c for c in item["choices"] if c == float(value)), None)
                except ValueError:
                    pass
            _need(match is not None, f"{item['label']}: choose one of {', '.join(map(str, item['choices']))}")
            out[name] = match
            continue
        try:
            value = float(value)
        except (TypeError, ValueError):
            raise SequenceError(f"{item['label']} must be a number") from None
        low, high = item.get("low"), item.get("high")
        _need(math.isfinite(value) and (low is None or value >= low) and (high is None or value <= high),
              f"{item['label']} must be between {low if low is not None else '−∞'} and {high if high is not None else '∞'}")
        out[name] = value
    return out


# -- evaluating ----------------------------------------------------------------


def _plain(message):
    return message if message.endswith(".") else message + "."


def evaluate(seq, captures, params, wiring, probe_list):
    """Turn recordings into signals, numbers and a verdict.

    wiring: input name -> {"channel": n, "probe": id}
    """
    warnings, signals = [], {}
    names = dict(params)
    for step in seq["steps"]:
        cap = captures[step["id"]]
        for name, item in seq["inputs"].items():
            probe = probe_list[wiring[name]["probe"]]
            trace = cap.traces[f"ch{wiring[name]['channel']}"]
            # Calibrating against a known current covers probe and scope together; 1 % is what we assume remains.
            calibration = probe.get("calibration") or {}
            gain_error = 0.01 if calibration else probe["gain_error"] + trace.error
            volts = probes.volts_per_unit(probe)
            step_size = abs(trace.gain / volts)
            steady = np.count_nonzero(trace.codes[1:] != trace.codes[:-1]) < 0.05 * trace.codes.size
            sig = Signal(cap.t0, cap.dt, trace.volts() / volts, probe["unit"], gain_error, probe["offset_error"], step_size,
                         0.0 if calibration.get("ac") else probe.get("ac_error", 0.0), step_size / 2 if steady else 0.0)
            signals[f"{step['id']}.{name}"] = sig
            if len(seq["steps"]) == 1:
                signals[name] = sig
            here = f" in step {step['id']}" if len(seq["steps"]) > 1 else ""
            if trace.clipped > 0:
                warnings.append(f"{item['label']}{here} went off the scope's range. "
                                "The real peak is higher: raise the range and record again.")
            used = int(trace.codes.max()) - int(trace.codes.min())
            if used < 12 and step["when"] == "trigger":
                warnings.append(f"{item['label']}{here} uses only {used} of the scope's 256 levels. "
                                "Lower the range for a finer reading.")
            if probe["max"] and max(abs(sig.y.max()), abs(sig.y.min())) > probe["max"]:
                warnings.append(f"{item['label']}{here} is above the {fmt(probe['max'], probe['unit'])} the probe is made for.")
            if item["needs_dc"] and not probe["dc"]:
                warnings.append(f"{probe['name']} cannot see direct current, so the direct-current results mean nothing.")
        if step["when"] == "trigger" and cap.t0 >= 0:
            warnings.append("There is no signal from before the trigger in this recording.")

    for name, item in seq["signals"].items():
        func = dsp.SIGNAL_OPS[item["op"]]
        ins = [signals[item[k]] for k in dsp.inputs(func)]
        args = {k: resolve(item[k], names) for k in dsp.arguments(func)[0] if k in item}
        try:
            signals[name] = func(*ins, **args)
        except AnalysisError as exc:
            raise AnalysisError(f"Cannot make “{name}”. {_plain(str(exc))}") from None

    decoded = {}
    for name, item in seq["decode"].items():
        try:
            decoded[name] = decode.run(_decoder(f"decode.{name}", item, names), signals)
        except AnalysisError as exc:
            warnings.append(f"Decoding was not possible. {_plain(str(exc))}")
            decoded[name] = []

    results = []
    for name, item in seq["measure"].items():
        row = {"id": name, "label": item.get("label"), "spread": None, "error": None}
        if "value" in item:
            try:
                row["value"] = float(calculate(str(item["value"]).lstrip("="), names))
            except AnalysisError as exc:  # usually a division by zero: show a dash, let the verdict explain
                row["value"], row["error"] = math.nan, str(exc)
            row["unit"] = item.get("unit", "")
        elif "count" in item:
            wanted = resolve(item.get("equals"), names)
            row["unit"] = ""
            row["value"] = float(sum(1 for _, events in decoded[item["count"]] for e in events
                                     if item.get("kind") in (None, e["kind"]) and wanted in (None, e["value"])))
        else:
            func, unit, spread = dsp.MEASURE_OPS[item["op"]]
            sig = signals[item["of"]]
            args = {k: resolve(item[k], names) for k in dsp.arguments(func)[0] if k in item}
            row["unit"] = {"same": sig.unit, "squared·s": f"{sig.unit}²s",
                           "times second": f"{sig.unit}s"}.get(unit, unit)
            try:
                if "from" in item or "to" in item:
                    sig = sig.cut(resolve(item.get("from"), names), resolve(item.get("to"), names))
                row["value"] = float(func(sig, **args))
                size = abs(row["value"])
                rule, _, ac = spread.partition(", ")
                row["spread"] = ({"gain": size * sig.gain_error + sig.offset_error, "gain only": size * sig.gain_error,
                                  "double": 2 * size * sig.gain_error}.get(rule, 0) + (sig.ac_error if ac else 0)) or None
                if row["spread"] and unit == "same":
                    row["spread"] += sig.rounding
            except AnalysisError as exc:
                if not item.get("optional"):
                    raise AnalysisError(f"Cannot measure “{item.get('label') or name}”. {_plain(str(exc))}") from None
                row["value"], row["error"] = math.nan, str(exc)
        names[name] = row["value"]
        row["text"] = fmt(row["value"], row["unit"])
        row["spread_text"] = fmt(row["spread"], row["unit"], 2) if row["spread"] else ""
        results.append(row)

    units = {r["id"]: r["unit"] for r in results}
    units.update({k: v.get("unit", "") for k, v in seq["params"].items()})

    def fill(text):
        def one(match):
            value = names[match.group(1)]
            return value if isinstance(value, str) else fmt(value, units.get(match.group(1), ""))
        return re.sub(r"{(\w+)}", one, text)

    verdict = []
    for item in seq["verdict"]:
        if item.get("otherwise") and verdict:
            continue
        if "if" in item and not calculate(str(item["if"]), names):
            continue
        verdict.append({"status": item["status"], "text": fill(item["say"])})
    overall = max((v["status"] for v in verdict), key=STATUSES.index, default="info")

    plots = [{"title": p["title"], "show": p["show"], "behind": p.get("behind"),
              "unit": signals[p["show"][0]].unit,
              "names": [seq["signals"].get(n, seq["inputs"].get(n.split(".")[-1], {})).get("label", n) for n in p["show"]],
              "lines": [{"at": float(resolve(line["at"], names)), "label": fill(line.get("label", ""))}
                        for line in p["lines"]]} for p in seq["plots"]]
    return {"signals": signals, "results": results, "verdict": verdict, "overall": overall,
            "warnings": list(dict.fromkeys(warnings)), "plots": plots,
            "decoded": [{"label": item.get("label") or decode.DECODERS[item["kind"]]["name"],
                         "lanes": [{"name": lane, "total": len(events), "events": events[:400]} for lane, events in decoded[name]]}
                        for name, item in seq["decode"].items()]}
