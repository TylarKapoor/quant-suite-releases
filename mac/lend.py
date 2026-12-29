"""Make mac-code.zip: the Mac's part of the suite's code, for a release that was made before it had one.

    python mac/lend.py PROGRAM-FOLDER SUITE-FOLDER      # with the Python the release was made with (build.py's: build/venv)

Compares the suite's folder with what is in the release and packs what differs, compiled as it is in the app itself. Its
made-for.json says what each part takes the place of, so take.py puts them only into a release where those are the same.
Once a release has the Mac's part in it, this isn't needed any more, and the file isn't used.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import marshal
import struct
import sys
import zipfile
from pathlib import Path

from take import Release, constants, shape

HERE = Path(__file__).resolve().parent


def main() -> None:
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    program, suite = Release(Path(sys.argv[1])), Path(sys.argv[2])
    modules, files, parts = {}, {}, {}
    for f in sorted((suite / "chroma").rglob("*.py")):
        rel = f.relative_to(suite)
        if f.name == "_build.py" or "__pycache__" in rel.parts:
            continue
        name = ".".join(rel.with_suffix("").parts).removesuffix(".__init__")
        code = compile(f.read_bytes(), rel.as_posix(), "exec", dont_inherit=True, optimize=0)
        there = program.code(name) if name in program.pyz.toc else None
        if there is not None and shape(there) == shape(code):
            continue
        modules[name] = shape(there) if there is not None else None
        parts[f"app/{rel.with_suffix('.pyc').as_posix()}"] = importlib.util.MAGIC_NUMBER + struct.pack("<III", 0, 0, 0) + marshal.dumps(code)
    for ours, theirs in (("web", "chroma-web"), ("assets", "chroma-assets")):
        for f in sorted(p for p in (suite / ours).rglob("*") if p.is_file() and p.name != ".DS_Store"):
            name = f"{theirs}/{f.relative_to(suite / ours).as_posix()}"
            there = program.inner / name
            if there.is_file() and there.read_bytes() == f.read_bytes():
                continue
            files[name] = hashlib.sha256(there.read_bytes()).hexdigest() if there.is_file() else None
            parts[f"data/{name}"] = f.read_bytes()
    made_for = {"version": constants(program.code("chroma"))["__version__"], "modules": modules, "files": files}
    out = HERE / "mac-code.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in {"made-for.json": json.dumps(made_for, indent=1).encode(), **parts}.items():
            z.writestr(zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0)), data, zipfile.ZIP_DEFLATED)  # the same parts, the same file
    print(f"{out.name} ({out.stat().st_size / 1e3:.0f} kB), made for {made_for['version']}:")
    for name, was in {**modules, **files}.items():
        print(f"  {name} ({'changed' if was else 'new'})")


if __name__ == "__main__":
    main()
