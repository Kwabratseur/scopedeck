# SPDX-License-Identifier: GPL-3.0-or-later
# PyInstaller recipe. Run it through packaging/build.py.
import os
import re
import sys
from importlib.metadata import distribution
from pathlib import Path

root = Path(SPECPATH).parent
sys.path.insert(0, str(root))
from scopedeck import __version__

here = root / "packaging"


def licences():
    """The licence texts of everything that ends up in the package."""
    yield str(root / "LICENSE"), "licenses/ScopeDeck"
    yield str(root / "THIRD-PARTY.md"), "licenses"
    for path in (Path(sys.base_prefix) / "LICENSE.txt", Path(os.__file__).parent / "LICENSE.txt"):
        if path.exists():
            yield str(path), "licenses/Python"
            break
    for name in ("numpy", "PyYAML", "pyinstaller"):
        for file in distribution(name).files:
            if "dist-info" in str(file) and re.search(r"licen[sc]e|copying", file.name, re.I):
                yield str(file.locate()), f"licenses/{name}/{file.parent.name}"


a = Analysis(
    [str(here / "launch.py")],
    pathex=[str(root)],
    datas=[*licences(), (str(root / "scopedeck" / "web"), "scopedeck/web"), (str(root / "scopedeck" / "data"), "scopedeck/data")],
    excludes=["tkinter", "matplotlib", "scipy", "PIL", "IPython", "pytest", "setuptools", "pip"],
)
if sys.platform.startswith("linux"):
    # Every desktop has these two. Bundling the build machine's copies would demand its newer glibc.
    # Libraries that the build machine preloads into every program are not ours either.
    preload = Path("/etc/ld.so.preload")
    foreign = {Path(name).name for name in preload.read_text().split()} if preload.exists() else set()
    a.binaries = [b for b in a.binaries if Path(b[0]).name not in foreign
                  and not Path(b[0]).name.startswith(("libstdc++.so", "libgcc_s.so"))]
pyz = PYZ(a.pure)

if sys.platform == "win32":
    # One file. The console closes at once when started from the desktop, and stays usable from a terminal.
    exe = EXE(pyz, a.scripts, a.binaries, a.datas, name="ScopeDeck", console=True, hide_console="hide-early",
              icon=str(here / "icon.ico"), upx=False)
else:
    mac = sys.platform == "darwin"
    exe = EXE(pyz, a.scripts, exclude_binaries=True, name="scopedeck", console=not mac, upx=False)
    folder = COLLECT(exe, a.binaries, a.datas, name="scopedeck", upx=False)
    if mac:
        app = BUNDLE(folder, name="ScopeDeck.app", icon=str(here / "icon.icns"), version=__version__,
                     bundle_identifier="org.scopedeck.app",
                     info_plist={"NSHighResolutionCapable": True,
                                 "NSLocalNetworkUsageDescription": "ScopeDeck talks to your oscilloscope over the network."})
