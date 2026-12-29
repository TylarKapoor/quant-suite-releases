# PyInstaller build of Quant Suite.app out of what take.py took from a Windows release. Run through build.py.
# -*- mode: python ; coding: utf-8 -*-

import json
import os
import sys
import sysconfig
from pathlib import Path

from macholib.mach_o import LC_BUILD_VERSION, LC_VERSION_MIN_MACOSX
from macholib.MachO import MachO
from PyInstaller.utils.hooks import collect_data_files

TAKEN = Path(os.environ["QS_TAKEN"])
WINDOWS = json.loads((TAKEN / "windows.json").read_text(encoding="utf-8"))
APP, DATA = TAKEN / "app", TAKEN / "data"
sys.path.insert(0, str(APP))
NAME = "Quant Suite"


def here(module: str) -> bool:
    """Whether a module of the Windows program is there to put in on a Mac too."""
    parts = module.split(".")
    for root in (str(APP), sysconfig.get_path("purelib"), sysconfig.get_path("platlib"), sysconfig.get_path("stdlib")):
        at = Path(root).joinpath(*parts)
        if at.is_dir() or any(at.with_name(at.name + end).is_file() for end in (".py", ".pyc", ".so")) or any(at.parent.glob(at.name + ".*.so")):
            return True
    return False


# Every module the Windows program holds, so that code which runs in one runs in the other (a strategy that asks for scipy,
# for instance); and what the windows are made with on a Mac.
hiddenimports = [m for m in WINDOWS["modules"] + WINDOWS["compiled"] if here(m)]
hiddenimports += ["chroma.mac", "chroma.macupdate", "chroma.selfcheck", "webview.platforms.cocoa", "WebKit", "UniformTypeIdentifiers",
                  "Quartz", "Security", "truststore"]
datas = [(str(d), d.name) for d in sorted(DATA.iterdir()) if d.is_dir()]
datas += collect_data_files("certifi") + collect_data_files("matplotlib")
excludes = ["yfinance", "curl_cffi", "tkinter", "_tkinter", "IPython", "jupyter", "pytest", "PyQt5", "PyQt6", "PySide2", "PySide6", "tests"]

a = Analysis(
    [str(Path(SPECPATH) / "entry.py")],
    pathex=[str(APP)],
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=[x for x in excludes if x not in WINDOWS["modules"]],
    module_collection_mode={"backtester": "pyz+py"},  # Backtesting Terminal shows its built-in strategies' code
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name=NAME, console=False, upx=False, target_arch="arm64")
coll = COLLECT(exe, a.binaries, a.datas, name=NAME, upx=False)


def oldest_macos(files) -> tuple:
    """The oldest macOS that every program and library in it runs on, and whose doing that is. None before 14: what keeps the
    Outpost's page awake while its window can't be seen (chroma/mac.py) came with it."""
    worst = ((14, 0), "the Outpost")
    for f in files:
        try:
            headers = MachO(str(f)).headers
        except (ValueError, OSError):
            continue  # not a program
        for h in headers:
            if h.header.cputype != 0x0100000C:  # not for Apple silicon
                continue
            for lc, cmd, _data in h.commands:
                if lc.cmd in (LC_BUILD_VERSION, LC_VERSION_MIN_MACOSX):
                    v = int(cmd.minos if lc.cmd == LC_BUILD_VERSION else cmd.version)
                    worst = max(worst, ((v >> 16, v >> 8 & 255), str(f)))
    return worst


needs, whose = oldest_macos([exe.name] + [source for _name, source, kind in a.binaries if kind in ("BINARY", "EXTENSION")])
print(f"It needs macOS {needs[0]}.{needs[1]} ({whose})")

icon = next((p for p in (DATA / "chroma-assets" / "chroma.icns", DATA / "chroma-assets" / "chroma.png") if p.is_file()), None)
app = BUNDLE(
    coll,
    name=f"{NAME}.app",
    icon=str(icon) if icon else None,
    bundle_identifier="com.chromafinancial.quantsuite",
    version=WINDOWS["version"],
    info_plist={
        "CFBundleName": NAME,
        "CFBundleDisplayName": NAME,
        "CFBundleShortVersionString": WINDOWS["version"],
        "CFBundleVersion": WINDOWS["version"],
        "NSHumanReadableCopyright": "Chroma Financial",
        "LSApplicationCategoryType": "public.app-category.finance",
        "LSMinimumSystemVersion": f"{needs[0]}.{needs[1]}",
        "NSHighResolutionCapable": True,
        "NSRequiresAquaSystemAppearance": False,  # its windows can be dark
        "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},  # its pages come from the app itself, at 127.0.0.1
        # What macOS shows when the app first reads a folder it asks about
        "NSDesktopFolderUsageDescription": "Quant Suite reads the price data you keep on your Desktop.",
        "NSDocumentsFolderUsageDescription": "Quant Suite reads the price data you keep in Documents.",
        "NSDownloadsFolderUsageDescription": "Quant Suite reads the price data you keep in Downloads, and saves files you download there.",
        "NSRemovableVolumesUsageDescription": "Quant Suite reads the price data you keep on this drive.",
        "NSNetworkVolumesUsageDescription": "Quant Suite reads the price data you keep on this server.",
        "NSLocalNetworkUsageDescription": "Quant Suite checks that a server or computer you chose on your network answers.",
    },
)
