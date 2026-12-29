"""Take the app out of a Windows release, for build.py: python take.py PROGRAM-FOLDER OUT-FOLDER [--suite FOLDER | --overlay ZIP]

PROGRAM-FOLDER is what the Windows installer installs. The app in it is the same on every system: compiled Python, pages
and pictures. This leaves in OUT-FOLDER:

    app/        its Python packages (the suite and its terminals), as they are in the release
    data/       its pages, pictures and other files, by the names the program finds them under
    windows.json  the version, every module the Windows program has, and the packages by others in it, with their versions

Run it with the Python the release was made with (build.py sees to that): compiled Python is only read by its own version.

A release made before the suite's own Python had the Mac's part in it is given that part here: from the suite's source
folder (--suite), or from a file kept beside this one (--overlay), which is used only where the code it takes the place of
is exactly the code it was made for.
"""

from __future__ import annotations

import argparse
import dis
import hashlib
import importlib.util
import json
import marshal
import re
import shutil
import struct
import subprocess
import sys
import types
import zipfile
from pathlib import Path

from PyInstaller.archive.readers import CArchiveReader

# Packages by others whose name to install them by isn't the one they are imported by ("" = only Windows has a use for it)
NAMES = {
    "PIL": "pillow", "attr": "attrs", "bs4": "beautifulsoup4", "dateutil": "python-dateutil", "dotenv": "python-dotenv",
    "et_xmlfile": "et-xmlfile", "fontTools": "fonttools", "markdown_it": "markdown-it-py", "mpl_toolkits": "matplotlib",
    "odf": "odfpy", "opentelemetry": "opentelemetry-api", "socks": "PySocks", "webview": "pywebview", "yaml": "PyYAML",
    "sklearn": "scikit-learn", "cv2": "opencv-python", "jose": "python-jose", "serial": "pyserial", "zmq": "pyzmq",
    "OpenSSL": "pyOpenSSL", "Crypto": "pycryptodome", "google": "protobuf", "docx": "python-docx", "pptx": "python-pptx",
    "clr": "", "clr_loader": "", "pythonnet": "", "pyreadline3": "", "win32com": "", "pythoncom": "", "pywintypes": "",
    "win32api": "", "winreg": "", "win32ctypes": "", "_distutils_hack": "", "setuptools": "", "pkg_resources": "",
    "_pytest": "", "pytest": "", "py": "", "iniconfig": "", "_pyi_rth_utils": "", "PyInstaller": "", "pip": "",
}
# ...and those whose name is the same, with a hyphen for an underscore. Anything in a release that is in neither list is
# taken over from it as it is, which works for a package that is all Python; build.py says so when one isn't.
SAME = set("""aiohappyeyeballs aiohttp aiosignal annotated_doc annotated_types anthropic anyio attrs bottle certifi cffi
charset_normalizer click colorama contourpy cramjam cryptography cycler defusedxml distro docstring_parser duckdb fastapi
fastparquet frozenlist fsspec h11 h2 hpack httpcore httptools httpx httpx_sse hyperframe idna importlib_metadata jinja2
jiter joblib jsonschema kiwisolver llvmlite lxml lz4 markupsafe matplotlib mdurl msgpack multidict narwhals numba numexpr
numpy openpyxl orjson outcome packaging pandas patsy platformdirs plotly pluggy polars propcache proxy_tools psutil pyarrow
pycparser pydantic pydantic_core pygments pyparsing pypdf pytz referencing regex requests rich rpds scipy seaborn six
sniffio sortedcontainers soupsieve starlette statsmodels sympy tabulate tenacity threadpoolctl tiktoken toml tornado tqdm
traitlets trio truststore typing_extensions typing_inspection tzdata tzlocal ujson urllib3 uvicorn watchfiles websocket
websockets wsproto xlrd xlsxwriter xxhash yarl zipp zstandard""".split())
VERSION_IN = ("", "._version", ".version", ".__about__", ".__version__", "._version_meson", "._meta", "._about", ".about",
              ".release", "._version_info", ".metadata", "._release", ".pkg_resources")
VERSION_AS = ("__version__", "version", "VERSION", "short_version", "full_version", "__version_info__", "version_tuple",
              "_VERSION", "ver", "vernum")


def plain(name: str) -> str:
    """A package's name as PyPI compares names: typing_extensions is typing-extensions."""
    return re.sub(r"[-_.]+", "-", name.strip()).lower()


def constants(code: types.CodeType) -> dict:
    """What a module's own lines give a name to: NAME = 'text' or a tuple of plain values, the first time."""
    out, last = {}, None
    for i in dis.get_instructions(code):
        if i.opname == "LOAD_CONST":
            last = i.argval
        elif i.opname in ("STORE_NAME", "STORE_GLOBAL"):
            if isinstance(last, (str, tuple)):
                out.setdefault(i.argval, last)
        elif not i.opname.startswith(("COPY", "EXTENDED")):
            last = None
    return out


def shape(code: types.CodeType) -> str:
    """The same for the same source, however it was compiled: a module's code without where it came from."""
    def of(c: types.CodeType):
        consts = [of(k) if isinstance(k, types.CodeType) else [type(k).__name__, sorted(map(repr, k)) if isinstance(k, frozenset) else repr(k)]
                  for k in c.co_consts]
        return [c.co_name, c.co_code.hex(), consts, list(c.co_names), list(c.co_varnames), list(c.co_freevars), list(c.co_cellvars),
                c.co_argcount, c.co_kwonlyargcount, c.co_flags]
    return hashlib.sha256(json.dumps(of(code)).encode()).hexdigest()


class Release:
    """The Windows program: its Python modules, and its files beside it."""

    def __init__(self, folder: Path):
        programs = [p for p in folder.glob("*.exe") if not p.name.lower().startswith("unins")]
        if len(programs) != 1 or not (folder / "_internal").is_dir():
            sys.exit(f"{folder} isn't the program's folder: found {[p.name for p in programs]}")
        self.inner = folder / "_internal"
        archive = CArchiveReader(str(programs[0]))
        inside = [name for name in archive.toc if name.lower().endswith(".pyz")]
        self.pyz = archive.open_embedded_archive(inside[0])
        self.names = sorted(self.pyz.toc)
        compiled = {".".join(p.relative_to(self.inner).with_suffix("").with_suffix("").parts) for p in self.inner.rglob("*.pyd")}
        self.compiled = sorted(c for c in compiled if c)
        self.tops = sorted({n.split(".")[0] for n in self.names} - set(sys.stdlib_module_names))

    def package(self, name: str) -> bool:
        return self.pyz.toc[name][0] in (1, 3)  # a package, or one without any code of its own

    def code(self, name: str) -> types.CodeType | None:
        try:
            got = self.pyz.extract(name)
        except Exception:
            return None
        return got if isinstance(got, types.CodeType) else None

    def version_of(self, top: str) -> str | None:
        for f in self.inner.glob("*.dist-info"):
            name, _, v = f.name[: -len(".dist-info")].rpartition("-")
            if name.lower().replace("-", "_") in (top.lower(), (NAMES.get(top) or top).lower().replace("-", "_")):
                return v
        for where in VERSION_IN:
            code = self.code(top + where) if top + where in self.pyz.toc else None
            found = constants(code) if code else {}
            for k in VERSION_AS:
                v = found.get(k)
                if isinstance(v, tuple) and len(v) > 1 and all(isinstance(x, (int, str)) for x in v):
                    v = ".".join(map(str, v))
                if isinstance(v, str) and re.match(r"^v?\d+(\.\d+)+([.+-]?(post|dev|a|b|rc)?\d*)?$", v.strip()):
                    return v.strip().lstrip("v")
        return None


def write_module(out: Path, name: str, package: bool, code: types.CodeType) -> None:
    target = out.joinpath(*name.split("."))
    target = target / "__init__.pyc" if package else target.with_name(target.name + ".pyc")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(importlib.util.MAGIC_NUMBER + struct.pack("<III", 0, 0, 0) + marshal.dumps(code))


def take_packages(release: Release, out: Path) -> tuple[dict, list[str], list[str]]:
    """Its own packages into out/, those by others by name and version. Also: which it took, and what it can't."""
    others, own, stuck = {}, [], []
    for top in release.tops:
        if top in NAMES or top in SAME:
            name = NAMES.get(top, top.replace("_", "-"))
            if name:
                others[name] = others.get(name) or release.version_of(top)
            continue
        if any(c == top or c.startswith(top + ".") for c in release.compiled):
            stuck.append(top)  # by someone else, and compiled for Windows
            continue
        own.append(top)
        sources = release.inner / top
        for name in (n for n in release.names if n == top or n.startswith(top + ".")):
            source = sources.joinpath(*name.split(".")[1:])
            source = source / "__init__.py" if release.package(name) else source.with_name(source.name + ".py")
            if source.is_file():  # a terminal that comes with its source (it shows its strategies' code) keeps it
                target = out / source.relative_to(release.inner)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)
                continue
            code = release.code(name)
            if code is not None:
                write_module(out, name, release.package(name), code)
    return others, own, stuck


def take_data(release: Release, out: Path) -> list[str]:
    """Every folder of its own that isn't a package's (chroma-web, researcher-web, adapters...)."""
    taken = []
    for d in sorted(p for p in release.inner.iterdir() if p.is_dir()):
        if d.name in release.tops or d.name in NAMES or d.name in SAME or d.name.endswith((".libs", ".dist-info", ".egg-info")):
            continue
        shutil.copytree(d, out / d.name)
        taken.append(d.name)
    for f in sorted(p for p in release.inner.rglob("*") if p.is_file() and p.suffix not in (".py", ".pyc", ".pyd")):
        top = f.relative_to(release.inner).parts[0]
        if (out.parent / "app" / top).is_dir():  # files that sit in one of its own packages
            target = out / f.relative_to(release.inner)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(f, target)
    return taken


def put_in(folder: Path, app: Path, data: Path) -> None:
    """The suite's own files (its Python package, its pages, its pictures) in place of the release's."""
    for name, into in (("chroma", app / "chroma"), ("web", data / "chroma-web"), ("assets", data / "chroma-assets")):
        for f in sorted(p for p in (folder / name).rglob("*") if p.is_file() and "__pycache__" not in p.parts):
            if f.name in (".DS_Store", "_build.py"):  # what is inside is the release's to say
                continue
            target = into / f.relative_to(folder / name)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(f, target)
            if f.suffix in (".py", ".pyc"):
                target.with_suffix(".pyc" if f.suffix == ".py" else ".py").unlink(missing_ok=True)


def put_overlay(file: Path, release: Release, app: Path, data: Path) -> None:
    with zipfile.ZipFile(file) as z:
        made_for = json.loads(z.read("made-for.json"))
        for name, want in made_for["modules"].items():
            code = release.code(name) if name in release.pyz.toc else None
            if (shape(code) if code else None) != want:
                sys.exit(f"This release has no Mac code in it, and {file.name} can't lend it any: it was made for {made_for['version']}, and "
                         f"{name} has changed since. Bring the Mac version's changes into the suite's code (git pull), then release again.")
        for name, want in made_for["files"].items():
            f = data / name
            if (hashlib.sha256(f.read_bytes()).hexdigest() if f.is_file() else None) != want:
                sys.exit(f"This release has no Mac code in it, and {file.name} can't lend it any: it was made for {made_for['version']}, and "
                         f"{name} has changed since. Bring the Mac version's changes into the suite's code (git pull), then release again.")
        for name in z.namelist():
            root = {"app": app, "data": data}.get(name.split("/")[0])
            if root is None or name.endswith("/") or ".." in name.split("/"):
                continue
            target = root / name.split("/", 1)[1]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(z.read(name))
            if target.suffix == ".pyc":
                target.with_suffix(".py").unlink(missing_ok=True)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--suite", type=Path)
    ap.add_argument("--overlay", type=Path)
    args = ap.parse_args()
    release, app, data = Release(args.folder), args.out / "app", args.out / "data"
    for d in (app, data):
        shutil.rmtree(d, ignore_errors=True)
        d.mkdir(parents=True)
    others, own, stuck = take_packages(release, app)
    told = release.inner / "packages.txt"  # the suite's tools/build.py writes it since the Mac version is made
    if told.is_file():
        exact = {}
        for line in told.read_text(encoding="utf-8").splitlines():
            name, _, v = line.partition("==")
            exact[plain(name)] = v.strip()
        others = {name: exact.get(plain(name)) or v for name, v in others.items()}
    folders = take_data(release, data)
    if args.suite:
        put_in(args.suite, app, data)
    elif "chroma.mac" not in release.pyz.toc:
        if not args.overlay or not args.overlay.is_file():
            sys.exit("This release has no Mac code in it (chroma/mac.py). Bring the Mac version's changes into the suite's code "
                     "(git pull), then release again.")
        put_overlay(args.overlay, release, app, data)
    version = constants(release.code("chroma"))["__version__"]
    said = {"version": version, "python": "{}.{}".format(*sys.version_info), "own": own, "folders": folders, "packages": others,
            "left_out": stuck, "modules": release.names, "compiled": release.compiled}
    (args.out / "windows.json").write_text(json.dumps(said, indent=1), encoding="utf-8")
    print(f"Version {version}: {', '.join(own)}; {', '.join(folders)}")
    unknown = [n for n, v in others.items() if not v]
    print(f"{len(others)} packages by others, {len(others) - len(unknown)} at a version the release tells" +
          (f"; not told: {', '.join(unknown)}" if unknown else ""))
    if stuck:
        print(f"WARNING: compiled for Windows and not known here, so left out: {', '.join(stuck)} (add them to NAMES or SAME in take.py)")


if __name__ == "__main__":
    main()
