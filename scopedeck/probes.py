# SPDX-License-Identifier: GPL-3.0-or-later
"""Probe profiles: how volts at the BNC translate into amperes or volts at the tip."""

import math
import re
import time

import yaml

from . import paths, yamlish

UNITS = {"current": "A", "voltage": "V"}
DEFAULTS = {"gain_error": 0.0, "offset_error": 0.0, "ac_error": 0.0, "bandwidth": None, "max": None, "jaw_mm": None,
            "dc": True, "note": "", "checked": ""}


def validate(raw) -> dict:
    if not isinstance(raw, dict):
        raise ValueError("A probe profile must be a list of named fields.")
    extra = set(raw) - set(DEFAULTS) - {"id", "name", "quantity", "volts_per_unit"}
    if extra:
        raise ValueError(f"Unknown field in probe profile: {', '.join(sorted(extra))}")
    probe = {**DEFAULTS, **raw}
    name = str(probe.get("name") or "").strip()
    if not name:
        raise ValueError("Give the probe a name.")
    probe["name"] = name
    probe["id"] = str(probe.get("id") or re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "probe")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", probe["id"]):
        raise ValueError("A probe id may contain only a-z, 0-9 and dashes.")
    if probe.get("quantity") not in UNITS:
        raise ValueError("quantity must be 'current' or 'voltage'.")
    for key in ("volts_per_unit", "gain_error", "offset_error", "ac_error", "bandwidth", "max", "jaw_mm"):
        if probe.get(key) in (None, ""):
            if key == "volts_per_unit":
                raise ValueError("Fill in what the probe outputs per ampere or volt.")
            probe[key] = DEFAULTS[key]
            continue
        try:
            probe[key] = float(probe[key])
        except (TypeError, ValueError):
            raise ValueError(f"{key} must be a number.") from None
        if not math.isfinite(probe[key]) or probe[key] < 0 or (key == "volts_per_unit" and probe[key] == 0):
            raise ValueError(f"{key} must be a positive number.")
    probe["dc"] = bool(probe["dc"])
    probe["unit"] = UNITS[probe["quantity"]]
    return probe


def _read(path):
    if not path.exists():
        return []
    return yamlish.load(path.read_text(encoding="utf-8")) or []


def load() -> dict:
    """All probes by id. The user's own profiles win from bundled ones."""
    probes, calibrations = {}, paths.load_json("calibrations.json", {})
    user_file = paths.user_dir() / "probes.yaml"
    for origin, path in (("bundled", paths.bundled() / "data" / "probes.yaml"), ("own", user_file)):
        for raw in _read(path):
            probe = validate(raw)
            probe["origin"] = origin
            probe["calibration"] = calibrations.get(probe["id"])
            probes[probe["id"]] = probe
    return probes


def _own():
    return [p for p in _read(paths.user_dir() / "probes.yaml")]


def _store(items):
    paths.write_text(paths.user_dir() / "probes.yaml", yaml.safe_dump(items, sort_keys=False, allow_unicode=True))


def save(raw) -> dict:
    probe = validate(raw)
    clean = {k: v for k, v in probe.items() if k != "unit" and v not in (None, "")}
    _store([p for p in _own() if p.get("id") != probe["id"]] + [clean])
    return probe


def delete(probe_id):
    _store([p for p in _own() if p.get("id") != probe_id])


def set_calibration(probe_id, gain, ac=False):
    """gain: what the probe shows divided by what really flows. None removes the calibration. ac: made with alternating current."""
    data = paths.load_json("calibrations.json", {})
    if gain is None:
        data.pop(probe_id, None)
    else:
        if not 0.5 < gain < 2:
            raise ValueError(f"A correction of {gain:.3g}× is not believable. Check the wiring and the probe range.")
        data[probe_id] = {"gain": gain, "date": time.strftime("%Y-%m-%d"), "ac": bool(ac)}
    paths.save_json("calibrations.json", data)


def volts_per_unit(probe) -> float:
    calibration = probe.get("calibration")
    return probe["volts_per_unit"] * (calibration["gain"] if calibration else 1.0)
