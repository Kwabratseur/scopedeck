#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build the packages for the system this runs on.

    python packaging/build.py                 everything this system can make
    python packaging/build.py appimage deb    only these

Linux makes appimage, deb, rpm and tar. Windows makes exe. macOS makes dmg.
Results land in dist/packages.

For Linux packages that also run on older systems, use a Python that itself supports them, as the
release workflow does with `uv venv --managed-python`.
"""

import os
import platform
import re
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HERE, WORK, OUT = ROOT / "packaging", ROOT / "build", ROOT / "dist" / "packages"
sys.path.insert(0, str(ROOT))
from scopedeck import __version__ as VERSION  # noqa: E402

SUMMARY = "Front panel and test sequences for network oscilloscopes"
URL = "https://github.com/Kwabratseur/scopedeck"
MAINTAINER = "Kwabratseur <6302538+Kwabratseur@users.noreply.github.com>"
ARCH = {"AMD64": "x86_64", "arm64": "aarch64"}.get(platform.machine(), platform.machine())
TOOL = "https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-{}.AppImage"


def run(*cmd, **kw):
    print("+", *cmd, flush=True)
    subprocess.run([str(c) for c in cmd], check=True, **kw)


def freeze():
    run(sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--distpath", WORK / "frozen",
        "--workpath", WORK / "pyinstaller", HERE / "scopedeck.spec")
    return WORK / "frozen"


def needed_glibc(folder):
    """The oldest glibc the frozen program can start with."""
    best = (2, 17)
    for path in folder.rglob("*"):
        if path.is_file() and path.read_bytes()[:4] == b"\x7fELF":
            text = subprocess.run(["objdump", "-T", str(path)], capture_output=True, text=True).stdout
            best = max([best, *((int(a), int(b)) for a, b in re.findall(r"GLIBC_(\d+)\.(\d+)", text))])
    return "%d.%d" % best


def tree(target, frozen):
    """The files of a Linux installation, below `target`."""
    shutil.rmtree(target, ignore_errors=True)
    shutil.copytree(frozen, target / "usr/lib/scopedeck", symlinks=True)
    for sub in ("usr/bin", "usr/share/applications", "usr/share/icons/hicolor/scalable/apps",
                "usr/share/icons/hicolor/256x256/apps", "usr/share/doc/scopedeck"):
        (target / sub).mkdir(parents=True, exist_ok=True)
    (target / "usr/bin/scopedeck").symlink_to("../lib/scopedeck/scopedeck")
    shutil.copy(HERE / "scopedeck.desktop", target / "usr/share/applications")
    shutil.copy(ROOT / "scopedeck/web/icon.svg", target / "usr/share/icons/hicolor/scalable/apps/scopedeck.svg")
    shutil.copy(HERE / "icon.png", target / "usr/share/icons/hicolor/256x256/apps/scopedeck.png")
    shutil.copy(ROOT / "LICENSE", target / "usr/share/doc/scopedeck/copyright")
    for path in target.rglob("*"):
        if not path.is_symlink():
            path.chmod(0o755 if path.is_dir() or os.access(path, os.X_OK) else 0o644)
    return target


def appimage(frozen, glibc):
    app = tree(WORK / "AppDir", frozen)
    shutil.copy(HERE / "scopedeck.desktop", app)
    shutil.copy(HERE / "icon.png", app / "scopedeck.png")
    (app / "AppRun").symlink_to("usr/lib/scopedeck/scopedeck")
    tool = Path(os.environ.get("APPIMAGETOOL", WORK / "appimagetool"))
    if not tool.exists():
        urllib.request.urlretrieve(TOOL.format(ARCH), tool)
    tool.chmod(0o755)
    runtime = ["--runtime-file", os.environ["APPIMAGE_RUNTIME"]] if os.environ.get("APPIMAGE_RUNTIME") else []
    target = OUT / f"ScopeDeck-{VERSION}-{ARCH}.AppImage"
    # Extract-and-run, because build machines and containers usually lack FUSE.
    run(tool, *runtime, "--no-appstream", app, target, env={**os.environ, "ARCH": ARCH, "APPIMAGE_EXTRACT_AND_RUN": "1"})


def deb(frozen, glibc):
    root = tree(WORK / "deb", frozen)
    arch = {"x86_64": "amd64", "aarch64": "arm64"}.get(ARCH, ARCH)
    size = sum(p.stat().st_size for p in root.rglob("*") if p.is_file() and not p.is_symlink()) // 1024
    (root / "DEBIAN").mkdir()
    (root / "DEBIAN/control").write_text(
        f"Package: scopedeck\nVersion: {VERSION}\nArchitecture: {arch}\nMaintainer: {MAINTAINER}\n"
        f"Installed-Size: {size}\nDepends: libc6 (>= {glibc}), libstdc++6, libgcc-s1 | libgcc1\nRecommends: xdg-utils\nSection: electronics\n"
        f"Priority: optional\nHomepage: {URL}\nDescription: {SUMMARY}\n"
        " Shows every setting of a Rigol DS1000Z oscilloscope in one clear window and\n"
        " runs repeatable test sequences, such as earth leakage at switch-on.\n")
    run("dpkg-deb", "--root-owner-group", "-Zxz", "--build", root, OUT / f"scopedeck_{VERSION}_{arch}.deb")


def rpm(frozen, glibc):
    root, top = tree(WORK / "rpmroot", frozen), WORK / "rpm"
    shutil.rmtree(top, ignore_errors=True)
    top.mkdir(parents=True)
    spec = top / "scopedeck.spec"
    spec.write_text(f"""Name: scopedeck
Version: {VERSION}
Release: 1
Summary: {SUMMARY}
License: GPL-3.0-or-later AND OFL-1.1
URL: {URL}
AutoReqProv: no
Requires: glibc >= {glibc}, libstdc++, libgcc
Recommends: xdg-utils
%define _build_id_links none
%define __os_install_post %{{nil}}
%define debug_package %{{nil}}

%description
Shows every setting of a Rigol DS1000Z oscilloscope in one clear window and runs
repeatable test sequences, such as earth leakage at switch-on.

%install
cp -a {root}/. %{{buildroot}}/

%files
%defattr(-,root,root,-)
/usr/bin/scopedeck
/usr/lib/scopedeck
/usr/share/applications/scopedeck.desktop
/usr/share/icons/hicolor/scalable/apps/scopedeck.svg
/usr/share/icons/hicolor/256x256/apps/scopedeck.png
/usr/share/doc/scopedeck
""")
    run("rpmbuild", "-bb", "--define", f"_topdir {top}", "--target", ARCH, spec)
    for path in (top / "RPMS").rglob("*.rpm"):
        shutil.copy(path, OUT)


def tar(frozen, glibc):
    run("tar", "-C", frozen.parent, "-czf", OUT / f"scopedeck-{VERSION}-linux-{ARCH}.tar.gz", frozen.name)


def main():
    wanted = sys.argv[1:]
    OUT.mkdir(parents=True, exist_ok=True)
    WORK.mkdir(exist_ok=True)
    frozen = freeze()
    if sys.platform == "win32":
        shutil.copy(frozen / "ScopeDeck.exe", OUT / f"ScopeDeck-{VERSION}-windows.exe")
    elif sys.platform == "darwin":
        stage = WORK / "dmg"
        shutil.rmtree(stage, ignore_errors=True)
        stage.mkdir()
        run("ditto", frozen / "ScopeDeck.app", stage / "ScopeDeck.app")
        (stage / "Applications").symlink_to("/Applications")
        run("hdiutil", "create", "-volname", "ScopeDeck", "-srcfolder", stage, "-ov", "-format", "UDZO",
            OUT / f"ScopeDeck-{VERSION}-macos-{ARCH}.dmg")
    else:
        folder = frozen / "scopedeck"
        glibc = needed_glibc(folder)
        print("Needs glibc", glibc)
        for kind in (appimage, deb, rpm, tar):
            if not wanted or kind.__name__ in wanted:
                kind(folder, glibc)
    for path in sorted(OUT.iterdir()):
        print(f"{path.stat().st_size / 1e6:7.1f} MB  {path.name}")


if __name__ == "__main__":
    main()
