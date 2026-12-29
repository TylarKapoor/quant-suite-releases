"""Have an installed Mac version update itself to a new one, start to finish.

    python3 mac/try_update.py Quant-Suite-0.24.0-mac.zip dist/Quant-Suite-0.24.1-mac.zip
    python3 mac/try_update.py dist/Quant-Suite-0.24.1-mac.zip      # to a copy of itself with a later number on it

The old app is unpacked into a folder of its own, where it keeps everything it writes, and is opened there without windows.
The release is served to it from this computer as GitHub serves one: latest.json as the Windows PC writes it, with macos.json
and the zip beside it once they are there. It has to find the new version, download it, try it and put it in its own place.
Then the new one is opened there, and its three terminals have to run.

The workflow does both before a Mac version is published: one that the version before it can't install would leave every Mac
where it is, and one that can't install the next would leave every Mac that has it there for good, with nobody told.
"""

from __future__ import annotations

import functools
import hashlib
import json
import os
import plistlib
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PORT = 48100  # and the three after it
LATER = "999.0.0"
HOME = f"http://127.0.0.1:{PORT}"
socket.getfqdn = lambda name="": name or "localhost"  # http.server asks it as it starts: on a Mac that can take 35 s


def ask(path: str, method: str = "GET"):
    """What the app answers, or None while nobody does."""
    req = urllib.request.Request(HOME + path, method=method, data=b"{}" if method == "POST" else None,
                                 headers={"X-Chroma": "1", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as exc:
        sys.exit(f"FAILED: {path} answered {exc.code} {exc.read().decode(errors='replace')}")
    except OSError:
        return None


def until(what: str, good, seconds: float = 120):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        got = good()
        if got:
            print(f"ok   {what}", flush=True)
            return got
        time.sleep(0.5)
    sys.exit(f"FAILED: {what} (waited {seconds:.0f} s)")


def reaches_github() -> bool:
    said = ask("/api/update/check", "POST")
    if said["status"] == "error":
        print(f"     it says: {said['error']}")
        time.sleep(10)
    return said["status"] != "error"


def unpacked(file: Path, into: Path) -> tuple[Path, str]:
    into.mkdir(parents=True)
    subprocess.run(["ditto", "-x", "-k", str(file), str(into)], check=True)
    app = next(into.glob("*.app"))
    return app, version_of(app)


def version_of(app: Path) -> str:
    return plistlib.loads((app / "Contents" / "Info.plist").read_bytes())["CFBundleShortVersionString"]


def later(file: Path, into: Path) -> Path:
    """The same app with a later number on it, to stand in for the version after it."""
    app, _ = unpacked(file, into)
    about = app / "Contents" / "Info.plist"
    about.write_bytes(plistlib.dumps({**plistlib.loads(about.read_bytes()), "CFBundleShortVersionString": LATER, "CFBundleVersion": LATER}))
    subprocess.run(["codesign", "--force", "--sign", "-", str(app)], check=True)
    out = into / f"Quant-Suite-{LATER}-mac.zip"
    subprocess.run(["ditto", "-c", "-k", "--keepParent", str(app), str(out)], check=True)
    return out


def main() -> None:
    if len(sys.argv) not in (2, 3):
        sys.exit(__doc__)
    root = Path(tempfile.mkdtemp(prefix="quant suite's update ")).resolve()  # a space and a quote, as some folders have
    old_zip = Path(sys.argv[1]).resolve()
    new_zip = Path(sys.argv[2]).resolve() if len(sys.argv) == 3 else later(old_zip, root / "later")
    feed = root / "feed"
    feed.mkdir()
    handler = functools.partial(SimpleHTTPRequestHandler, directory=str(feed))
    SimpleHTTPRequestHandler.log_message = lambda *a: None
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    env = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(root / "home"), "TMPDIR": os.environ.get("TMPDIR", "/tmp"),
           "CHROMA_UPDATE_FEED": f"{base}/latest.json", "CHROMA_UPDATE_NO_RELAUNCH": "1",  # opened again below, without windows
           **{f"{k}_HOME": str(root / k.lower()) for k in ("CHROMA", "RESEARCHER", "BACKTESTER", "TRADER")}}
    (root / "home").mkdir()
    updates, open_now = root / "chroma" / "updates", []

    def start(app: Path, version: str) -> subprocess.Popen:
        program = app / "Contents" / "MacOS" / app.stem
        with open(root / "app.log", "ab") as log:
            open_now.append(subprocess.Popen([str(program), "--browser", "--no-browser", "--port", str(PORT)], env=env, cwd="/", stdout=log, stderr=log))
        until(f"{version} opens", lambda: (ask("/api/app") or {}).get("version") == version)
        until("its three terminals run", lambda: all(t["running"] for t in ask("/api/terminals") or [{"running": False}]))
        return open_now[-1]

    try:
        app, old = unpacked(old_zip, root / "Applications")
        new = version_of(unpacked(new_zip, root / "new")[0])
        shutil.copy2(new_zip, feed)
        (feed / "latest.json").write_text(json.dumps({"version": new, "notes": "A test.", "platforms": {"windows": {"url": f"{base}/x.exe"}}}))
        # The rest is asked of this computer: that the app reaches GitHub, whose certificate it has to trust, shows only here.
        feed_here = env.pop("CHROMA_UPDATE_FEED")
        running = start(app, old)
        until("it reaches GitHub", reaches_github, 120)
        running.terminate()
        running.wait(60)
        env["CHROMA_UPDATE_FEED"] = feed_here
        running = start(app, old)
        looks = ask("/api/update/status")["repo"] or "nowhere"
        if new == LATER and looks.lower() != os.environ.get("GITHUB_REPOSITORY", looks).lower():
            sys.exit(f"FAILED: when nobody tells it otherwise, it looks for updates in {looks}")
        said = ask("/api/update/check", "POST")
        if said["status"] != "unavailable":
            sys.exit(f"FAILED: with nothing for a Mac there yet, it says {said['status']}: {said['error']}")
        (feed / "macos.json").write_text(json.dumps({"version": new, "name": new_zip.name, "size": new_zip.stat().st_size, "url": f"{base}/{new_zip.name}",
                                                     "sha256": hashlib.sha256(new_zip.read_bytes()).hexdigest()}))
        said = ask("/api/update/check", "POST")
        if said["status"] != "available":
            sys.exit(f"FAILED: once it is there, it says {said['status']}: {said['error']}")
        print(f"ok   it finds {new} once it is there")
        ask("/api/update/download", "POST")
        said = until("it downloads it and tries it", lambda: (lambda s: s if s["status"] not in ("available", "downloading") else None)(ask("/api/update/status")), 600)
        if said["status"] != "ready":
            sys.exit(f"FAILED: it says {said['status']}: {said['error']}")
        ask("/api/update/install", "POST")
        running.terminate()  # as closing its windows would
        running.wait(60)
        until("the script is done", lambda: (updates / "not-installed.txt").exists() or "done" in (updates / "install.log").read_text(), 180)
        if (updates / "not-installed.txt").exists():
            sys.exit(f"FAILED: {(updates / 'not-installed.txt').read_text()}")
        if version_of(app) != new or [p.name for p in app.parent.iterdir()] != [app.name]:
            sys.exit(f"FAILED: version {version_of(app)} is there, among {[p.name for p in app.parent.iterdir()]}")
        subprocess.run(["codesign", "--verify", "--deep", "--strict", str(app)], check=True)
        if "com.apple.quarantine" in subprocess.run(["xattr", "-r", str(app)], capture_output=True, text=True).stdout:
            sys.exit("FAILED: the new app is marked as a download, so macOS would stop it")
        start(app, old if new == LATER else new)  # the copy's own code goes on saying what it is
        print(f"\n{old} became {new}.")
    except BaseException:
        for log in (root / "app.log", updates / "install.log"):
            if log.exists():
                print(f"\n----- {log.name}\n{log.read_text(errors='replace')[-6000:]}")
        raise
    finally:
        for p in open_now:
            p.kill()
            p.wait()
        server.shutdown()
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    main()
