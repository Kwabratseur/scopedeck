# SPDX-License-Identifier: GPL-3.0-or-later
"""Where bundled data lives and where the user's own files go."""

import json
import os
import sys
import tempfile
from pathlib import Path


def bundled() -> Path:
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return Path(base) / "scopedeck"
    return Path(__file__).resolve().parent


def user_dir() -> Path:
    override = os.environ.get("SCOPEDECK_HOME")
    if override:
        root = Path(override)
    elif sys.platform == "win32":
        root = Path(os.environ.get("APPDATA", Path.home())) / "ScopeDeck"
    elif sys.platform == "darwin":
        root = Path.home() / "Library" / "Application Support" / "ScopeDeck"
    else:
        root = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "scopedeck"
    root.mkdir(parents=True, exist_ok=True)
    return root


def user_sub(name: str) -> Path:
    path = user_dir() / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def write_text(path: Path, text: str) -> None:
    """Replace a file in one step, so a crash never leaves half a file."""
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def load_json(name: str, default):
    try:
        return json.loads((user_dir() / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def save_json(name: str, value) -> None:
    write_text(user_dir() / name, json.dumps(value, indent=2, ensure_ascii=False) + "\n")
