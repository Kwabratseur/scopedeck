# SPDX-License-Identifier: GPL-3.0-or-later
"""Show the interface in its own window when a Chromium-type browser is installed, else in a tab."""

import os
import shutil
import subprocess
import sys
import webbrowser
from pathlib import Path


def _candidates():
    if sys.platform == "win32":
        for base in filter(None, (os.environ.get(v) for v in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"))):
            for tail in (r"Google\Chrome\Application\chrome.exe", r"Microsoft\Edge\Application\msedge.exe",
                         r"BraveSoftware\Brave-Browser\Application\brave.exe"):
                yield str(Path(base) / tail)
    elif sys.platform == "darwin":
        for name in ("Google Chrome", "Microsoft Edge", "Chromium", "Brave Browser"):
            yield f"/Applications/{name}.app/Contents/MacOS/{name}"
    else:
        for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge", "brave-browser"):
            found = shutil.which(name)
            if found:
                yield found


def _clean_env():
    """A frozen Linux build changes LD_LIBRARY_PATH; other programs must get the original back."""
    env = dict(os.environ)
    if getattr(sys, "frozen", False) and sys.platform.startswith("linux"):
        original = env.pop("LD_LIBRARY_PATH_ORIG", None)
        env.pop("LD_LIBRARY_PATH", None)
        if original:
            env["LD_LIBRARY_PATH"] = original
    return env


def show(url, own_window=True):
    if own_window:
        for path in _candidates():
            if Path(path).exists():
                try:
                    subprocess.Popen([path, f"--app={url}", "--window-size=1360,860"], env=_clean_env(),
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
                    return
                except OSError:
                    continue
    if getattr(sys, "frozen", False) and sys.platform.startswith("linux") and shutil.which("xdg-open"):
        subprocess.Popen(["xdg-open", url], env=_clean_env(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return
    webbrowser.open(url)
