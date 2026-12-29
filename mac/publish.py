"""Add the Mac version to a release, beside its Windows installer, and tell the Macs it is installed on.

    python3 mac/publish.py v0.24.0 dist        # what build.py left in dist
    python3 mac/publish.py v0.24.0 --there     # does the release have its Mac version already? (exit 0: yes, 3: not yet)

It uploads the disk image and the zip, checks that they arrived whole, and adds macos.json last: installed Macs look for it
beside the release's latest.json, so they find a version once all of it is there. latest.json itself, which every Windows
copy updates from, is never touched.

It can be run again at any time: what is already right is left alone. Needs GH_TOKEN, a token that can write to the
repository, which is GITHUB_REPOSITORY (owner/name); the workflow has both.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

API = os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/")
REPO = os.environ.get("GITHUB_REPOSITORY", "TylarKapoor/quant-suite-releases")
SAYS = "macos.json"  # what an installed Mac reads (chroma/updater.py, _mac_part)
WAITS = (2, 5, 15, 30)  # GitHub's servers have their minutes


class Failed(Exception):
    pass


def ask(method: str, url: str, body=None, *, kind: str = "application/json", size: int | None = None, token: bool = True) -> bytes:
    """One request to GitHub. A trouble of the network's or the server's own is a ConnectionError, worth trying again."""
    if isinstance(body, dict):
        body = json.dumps(body).encode()
    req = urllib.request.Request(url, data=body, method=method, headers={
        "User-Agent": "quant-suite-releases", "Accept": "application/vnd.github+json" if token else "*/*"})
    if body is not None:
        req.add_header("Content-Type", kind)
        if size is not None:
            req.add_header("Content-Length", str(size))
    if token:  # not passed on to where GitHub keeps the files
        req.add_unredirected_header("Authorization", f"Bearer {os.environ['GH_TOKEN']}")
    try:
        with urllib.request.urlopen(req, timeout=900 if size else 60) as r:
            return r.read()
    except urllib.error.HTTPError as exc:
        said = exc.read().decode("utf-8", "replace")[:500]
        if exc.code >= 500 or exc.code in (408, 429):
            raise ConnectionError(f"{method} {url}: {exc.code} {said}") from None
        raise Failed(f"{method} {url}: {exc.code} {said}") from None
    except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
        raise ConnectionError(f"{method} {url}: {exc}") from None


def patiently(do):
    """do(), again after a while if the network or GitHub had trouble."""
    for wait in (*WAITS, None):
        try:
            return do()
        except ConnectionError as exc:
            if wait is None:
                raise Failed(str(exc)) from None
            print(f"  trying again in {wait} s ({exc})", flush=True)
            time.sleep(wait)


def release(tag: str) -> dict:
    return patiently(lambda: json.loads(ask("GET", f"{API}/repos/{REPO}/releases/tags/{urllib.parse.quote(tag)}")))


def assets(rel: dict) -> dict[str, dict]:
    """The release's files as they are now, by name."""
    got = patiently(lambda: json.loads(ask("GET", f"{API}/repos/{REPO}/releases/{rel['id']}/assets?per_page=100")))
    return {a["name"]: a for a in got}


def delete(asset: dict) -> None:
    patiently(lambda: ask("DELETE", f"{API}/repos/{REPO}/releases/assets/{asset['id']}"))


def whole(asset: dict | None, data: Path) -> bool:
    """Whether a file on the release is this one, going by its size and, where GitHub tells it, its SHA-256."""
    if not asset or asset.get("state") != "uploaded" or asset.get("size") != data.stat().st_size:
        return False
    said = asset.get("digest") or ""
    return not said.startswith("sha256:") or said[7:] == hashlib.sha256(data.read_bytes()).hexdigest()


def upload(rel: dict, file: Path, name: str) -> None:
    """A file onto the release under a name, whatever was there under it, and there whole."""
    def once():
        have = assets(rel).get(name)
        if whole(have, file):
            return
        if have:  # an older one, or what an upload that broke off left behind
            delete(have)
        print(f"Uploading {name} ({file.stat().st_size / 1e6:.1f} MB)", flush=True)
        kind = "application/json" if name.endswith(".json") else "application/octet-stream"
        with open(file, "rb") as f:
            ask("POST", rel["upload_url"].split("{")[0] + "?" + urllib.parse.urlencode({"name": name}), f, kind=kind, size=file.stat().st_size)
        if not whole(assets(rel).get(name), file):
            raise ConnectionError(f"{name} didn't arrive whole")
    patiently(once)


def publish(tag: str, out: Path) -> None:
    made = json.loads((out / SAYS).read_text(encoding="utf-8"))
    if tag.lstrip("v") != made["version"]:
        raise Failed(f"What is in {out} is {made['version']}, not {tag}.")
    rel = release(tag)
    if rel.get("immutable"):
        raise Failed("The release is immutable (a setting of the repository's), so nothing can be added to it. Turn that off for the next one.")
    have = assets(rel)
    made["url"] = f"{rel['html_url'].replace('/releases/tag/', '/releases/download/')}/{made['name']}"
    (out / SAYS).write_text(json.dumps(made, indent=2), encoding="utf-8")
    if SAYS in have and not whole(have[SAYS], out / SAYS):
        delete(have[SAYS])  # it is about another build, whose zip is about to go
    for name in (made["image"], made["name"], SAYS):
        upload(rel, out / name, name)
    print(f"The Mac version of {made['version']} is out: {rel['html_url']}")


def there(tag: str) -> bool:
    """Whether a release already has its Mac version, all of it."""
    have = assets(release(tag))
    if SAYS not in have:
        return False
    made = json.loads(patiently(lambda: ask("GET", have[SAYS]["browser_download_url"], token=False)))
    zipped = have.get(made["name"])
    return bool(zipped and made["image"] in have and zipped["size"] == made["size"])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("tag")
    ap.add_argument("out", type=Path, nargs="?", default=Path("dist"))
    ap.add_argument("--there", action="store_true")
    args = ap.parse_args()
    if not os.environ.get("GH_TOKEN"):
        sys.exit("GH_TOKEN isn't set.")
    try:
        if args.there:
            yes = there(args.tag)
            print(f"{args.tag} {'has' if yes else 'does not have'} its Mac version")
            sys.exit(0 if yes else 3)
        publish(args.tag, args.out)
    except Failed as exc:
        sys.exit(f"The Mac version wasn't published: {exc}")


if __name__ == "__main__":
    main()
