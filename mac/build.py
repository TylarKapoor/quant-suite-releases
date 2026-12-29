"""Build the Mac version of Quant Suite out of a Windows release.

    python3 mac/build.py Quant-Suite-Setup-0.24.0.exe      # or the folder the installer installs

What is in a Windows release is the app itself: its Python code, its pages and its pictures, the same on both systems. Only
Python and the packages with compiled parts differ between the two. So this takes the app out of the Windows release
(take.py), puts it together with a Mac's Python of the same version and the same packages at the same versions, makes
"Quant Suite.app" (quant-suite.spec), starts it to see that all of it works, and leaves in --out:

    Quant-Suite-<version>-mac.dmg    for people: a disk image, to drag the app to Applications from
    Quant-Suite-<version>-mac.zip    for installed copies, which update themselves from it (it has nothing to mount)
    macos.json                       the zip's name, size and SHA-256, which goes on the release beside latest.json (publish.py)

Needs an Apple silicon Mac and uv (https://docs.astral.sh/uv/), which gets the Python. It uses nothing else, and nothing
of the computer's own Python.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
NAME = "Quant Suite"
MACOS = "14.0"  # the oldest macOS it is for: GitHub's Mac is newer, and packages have builds for newer ones too


def say(text: str) -> None:
    print(f"\n== {text}", flush=True)


def run(*cmd, env: dict | None = None, **options) -> subprocess.CompletedProcess:
    print("$", " ".join(map(str, cmd)), flush=True)
    return subprocess.run([str(c) for c in cmd], check=True, env=env, **options)


def uv() -> str:
    found = os.environ.get("UV") or shutil.which("uv")
    if not found:
        sys.exit("uv is needed: https://docs.astral.sh/uv/getting-started/installation/")
    return found


def program_folder(release: Path, work: Path) -> Path:
    if release.is_dir():
        return release
    say(f"Unpacking {release.name}")
    into = work / "windows"
    shutil.rmtree(into, ignore_errors=True)
    run(sys.executable, "-I", HERE / "inno.py", release, into)
    return into


def python_of(program: Path) -> str:
    """The Python the release was made with ("3.12"), whose compiled code only the same version reads."""
    for dll in (program / "_internal").glob("python3*.dll"):
        m = re.fullmatch(r"python(3)(\d+)\.dll", dll.name)
        if m:
            return f"{m.group(1)}.{m.group(2)}"
    sys.exit("The release's own Python wasn't found (python3xx.dll).")


def install(python: Path, packages: dict[str, str | None]) -> None:
    """The release's packages at its versions, and the Mac's. A version there is none of for a Mac gives way to the nearest
    that goes with the rest, and that is said."""
    wanted = [f"{n}=={v}" if v else n for n, v in sorted(packages.items()) if n.lower() != "pywebview"]
    here = ["--python", python, "--python-platform", "aarch64-apple-darwin"]  # (that, with MACOSX_DEPLOYMENT_TARGET, not this Mac's own)
    base = [uv(), "pip", "install", *here, "-r", HERE / "packages.txt"]
    if subprocess.run([str(c) for c in (*base, *wanted)]).returncode == 0:
        return
    print("Not all of these can be had together for a Mac. Finding out which:", flush=True)
    kept = []
    for w in wanted:
        name = w.split("==")[0]
        alone = subprocess.run([str(c) for c in (uv(), "pip", "install", *here, "--dry-run", "--no-deps", w)], capture_output=True, text=True)
        if alone.returncode:
            print(f"WARNING: {w} can't be had for a Mac: another version is used")
        kept.append(w if alone.returncode == 0 else name)
    if subprocess.run([str(c) for c in (*base, *kept)]).returncode == 0:
        return
    print("WARNING: these versions don't go together on a Mac: the newest that do are used")
    run(*base, *(w.split("==")[0] for w in wanted))


def missing(work: Path) -> list[str]:
    """What the app's own code asks for that the Windows program has and the Mac app doesn't."""
    windows = json.loads((work / "taken" / "windows.json").read_text(encoding="utf-8"))
    there = {*windows["modules"], *windows["compiled"]} - {"clr", "pythonnet"}  # (those two are Windows' own way to a window)
    out = []
    for warned in (work / "pyi").rglob("warn-*.txt"):
        for line in warned.read_text(encoding="utf-8").splitlines():
            m = re.match(r"missing module named '?([\w.]+)'? - imported by (.*)", line)
            if m and m.group(1) in there:
                by = sorted({w.group(1) for w in re.finditer(r"([\w.]+) \(", m.group(2)) if w.group(1).split(".")[0] in windows["own"]})
                if by:
                    out.append(f"{m.group(1)} (asked for by {', '.join(by)})")
    return out


def try_out(app: Path) -> list[str]:
    """Every part of it started, with data of its own that goes again after (chroma/selfcheck.py). What it warns of comes back:
    something made for the Mac that has no place in this version's code any more."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CHROMA_", "RESEARCHER_", "BACKTESTER_", "TRADER_", "PYTHON", "UV_"))}
    env["http_proxy"] = "http://127.0.0.1:9"  # as on a Mac whose web goes through one: its own pages must not
    said = run(app / "Contents" / "MacOS" / NAME, "--check", env=env, timeout=600, cwd="/", stdout=subprocess.PIPE, encoding="utf-8").stdout
    print(said, flush=True)
    return [line.removeprefix("WARNING: ") for line in said.splitlines() if line.startswith("WARNING: ")]


def disk_image(app: Path, out: Path) -> None:
    """The app beside a link to Applications, to drag it there."""
    import dmgbuild

    out.unlink(missing_ok=True)
    settings = {
        "files": [str(app)], "symlinks": {"Applications": "/Applications"}, "format": "ULFO", "filesystem": "HFS+",
        "icon_locations": {app.name: (170, 190), "Applications": (470, 190)}, "icon_size": 128, "text_size": 13,
        "window_rect": ((200, 200), (640, 420)), "default_view": "icon-view", "background": "#f6f6f6",
        "show_status_bar": False, "show_tab_view": False, "show_toolbar": False, "show_pathbar": False, "show_sidebar": False,
    }
    for left in (4, 3, 2, 1, 0):  # "Resource busy", now and then, on GitHub's computers
        try:
            dmgbuild.build_dmg(str(out), NAME, settings=settings)
            return
        except Exception as exc:
            print(f"The disk image couldn't be made: {exc}")
            if not left:
                raise
            time.sleep(10)


def check_downloads(image: Path, zipped: Path) -> None:
    """The app in each is whole."""
    with tempfile.TemporaryDirectory() as place:
        run("ditto", "-x", "-k", zipped, place)
        run("codesign", "--verify", "--deep", "--strict", Path(place) / f"{NAME}.app")
    with tempfile.TemporaryDirectory() as place:
        run("hdiutil", "attach", image, "-nobrowse", "-readonly", "-noautoopen", "-mountpoint", place, stdout=subprocess.DEVNULL)
        try:
            run("codesign", "--verify", "--deep", "--strict", Path(place) / f"{NAME}.app")
        finally:
            run("hdiutil", "detach", place, "-force", stdout=subprocess.DEVNULL)


def put_together(args: argparse.Namespace) -> None:
    """The second half, run by the Mac Python the app is made with."""
    work, taken = args.work, args.work / "taken"
    say("Taking the app out of the release")
    overlay = HERE / "mac-code.zip"
    run(sys.executable, HERE / "take.py", args.release, taken, *(("--suite", args.suite) if args.suite else ("--overlay", overlay)))
    windows = json.loads((taken / "windows.json").read_text(encoding="utf-8"))
    if args.version:  # another one's number, to try updating from one to the other
        windows["version"] = args.version
        (taken / "windows.json").write_text(json.dumps(windows, indent=1), encoding="utf-8")
        for old in (taken / "app" / "chroma").glob("__init__.py*"):
            old.unlink()
        (taken / "app" / "chroma" / "__init__.py").write_text(f'__version__ = "{args.version}"\n', encoding="utf-8")
    version = windows["version"]

    say("Its packages")
    install(Path(sys.executable), windows["packages"])

    say(f"Making {NAME}.app {version}")
    env = {**os.environ, "QS_TAKEN": str(taken), "PYTHONDONTWRITEBYTECODE": "1", "PYINSTALLER_STRICT_BUNDLE_CODESIGN_ERROR": "1",
           "PYINSTALLER_CONFIG_DIR": str(work / "pyinstaller")}
    run(sys.executable, "-m", "PyInstaller", HERE / "quant-suite.spec", "--noconfirm", "--log-level", "WARN",
        "--distpath", work / "dist", "--workpath", work / "pyi", env=env, cwd=work)
    app = work / "dist" / f"{NAME}.app"
    lost = missing(work)
    if lost:
        sys.exit("The Mac app lacks what its own code asks for: " + "; ".join(lost) + ". See NAMES and SAME in take.py.")

    say("Trying it")
    run("xattr", "-cr", app)  # nothing of the files it was made from (that they were downloaded, for one)
    run("codesign", "--verify", "--deep", "--strict", app)
    warned = try_out(app)

    say("Its downloads")
    args.out.mkdir(parents=True, exist_ok=True)
    image, zipped = (args.out / f"Quant-Suite-{version}-mac.{kind}" for kind in ("dmg", "zip"))
    disk_image(app, image)
    zipped.unlink(missing_ok=True)
    run("ditto", "-c", "-k", "--keepParent", app, zipped)
    check_downloads(image, zipped)
    with open(app / "Contents" / "Info.plist", "rb") as f:
        needs = plistlib.load(f)["LSMinimumSystemVersion"]
    said = {"version": version, "name": zipped.name, "size": zipped.stat().st_size, "sha256": hashlib.sha256(zipped.read_bytes()).hexdigest(),
            "needs": needs, "image": image.name, **({"left_out": warned} if warned else {})}
    (args.out / "macos.json").write_text(json.dumps(said, indent=2), encoding="utf-8")
    print(f"\n{image.name} ({image.stat().st_size / 1e6:.0f} MB), {zipped.name} ({said['size'] / 1e6:.0f} MB), in {args.out}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("release", type=Path, help="the Windows installer, or the folder it installs")
    ap.add_argument("--out", type=Path, default=Path("dist"), help="where the disk image goes")
    ap.add_argument("--work", type=Path, default=Path("build"), help="where the work is done")
    ap.add_argument("--suite", type=Path, help="take the suite's own code from this folder (quant-suite) instead of the release")
    ap.add_argument("--version", help="for trying updates out: call it this version")
    ap.add_argument("--inside", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args()
    if sys.platform != "darwin" or os.uname().machine != "arm64":
        sys.exit("The Mac version is built on an Apple silicon Mac.")
    args.release, args.out, args.work = args.release.resolve(), args.out.resolve(), args.work.resolve()
    args.suite = args.suite.resolve() if args.suite else None
    if args.inside:
        put_together(args)
        return
    args.work.mkdir(parents=True, exist_ok=True)
    program = program_folder(args.release, args.work)
    wanted = python_of(program)
    venv = args.work / "venv"
    say(f"Python {wanted}")
    shutil.rmtree(venv, ignore_errors=True)
    run(uv(), "venv", "--python-preference", "only-managed", "--python", wanted, venv)
    python = venv / "bin" / "python"
    run(uv(), "pip", "install", "--python", python, "-r", HERE / "packages.txt")
    env = {**os.environ, "UV": uv(), "PYTHONDONTWRITEBYTECODE": "1", "MACOSX_DEPLOYMENT_TARGET": MACOS}
    rest = [*(("--suite", args.suite) if args.suite else ()), *(("--version", args.version) if args.version else ())]
    run(python, Path(__file__).resolve(), program, "--out", args.out, "--work", args.work, *rest, "--inside", env=env)


if __name__ == "__main__":
    main()
