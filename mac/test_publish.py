"""publish.py against a stand-in for GitHub: python3 mac/test_publish.py"""

import hashlib
import json
import os
import re
import socketserver
import sys
import tempfile
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.update(GH_TOKEN="test", GITHUB_REPOSITORY="o/r")
import publish  # noqa: E402

WINDOWS = {"name": "Setup.exe", "size": 5, "sha256": "aa", "url": "https://example.com/Setup.exe"}
FEED = {"version": "0.24.0", "date": "2026-12-29", "notes": "What changed.", "trading": "0.2.0", "platforms": {"windows": WINDOWS}}


class GitHub(ThreadingHTTPServer):
    """One release and its files, with GitHub's own manners: a name is there once, files are kept on another computer that
    turns away whoever shows it a token, and an upload that breaks off leaves a stump behind."""

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server_port}"
        self.files, self.ids, self.log, self.trouble, self.immutable = {}, 100, [], {}, False
        self.add("latest.json", json.dumps(FEED, indent=2).encode())
        self.add("Setup.exe", b"setup")

    def server_bind(self):  # without http.server's look-up of this computer's name, which can take half a minute
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address

    def add(self, name, data, state="uploaded"):
        self.ids += 1
        self.files[self.ids] = {"id": self.ids, "name": name, "data": data, "state": state}

    def named(self, name):
        return next((f for f in self.files.values() if f["name"] == name), None)

    def shown(self, f):
        return {"id": f["id"], "name": f["name"], "state": f["state"], "size": len(f["data"]), "browser_download_url": f"{self.base}/o/r/releases/download/v0.24.0/{f['name']}",
                "digest": "sha256:" + hashlib.sha256(f["data"]).hexdigest() if f["state"] == "uploaded" else None}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def answer(self, code, body=None, **headers):
        data = body if isinstance(body, bytes) else json.dumps(body).encode() if body is not None else b""
        self.send_response(code)
        for k, v in {"Content-Length": str(len(data)), **headers}.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def handle_any(self):
        gh, path = self.server, urllib.parse.urlsplit(self.path)
        sent = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.command != "GET":
            gh.log.append(f"{self.command} {path.path.rsplit('/', 1)[-1]}")
        trouble = gh.trouble.get(self.command)
        if trouble:
            what = trouble.pop(0)
            if what == "stump":
                gh.add(urllib.parse.parse_qs(path.query)["name"][0], sent[:3], "starter")
            if what:
                return self.answer(502, {"message": "Server Error"})
        if path.path.startswith("/kept/"):
            if self.headers.get("Authorization"):
                return self.answer(400, b"InvalidAuthenticationInfo")
            return self.answer(200, gh.files[int(path.path[6:])]["data"])
        if m := re.fullmatch(r"/o/r/releases/download/v0.24.0/(.+)", path.path):
            f = gh.named(urllib.parse.unquote(m[1]))
            return self.answer(302, Location=f"{gh.base}/kept/{f['id']}") if f else self.answer(404, b"Not Found")
        if self.headers.get("Authorization") != "Bearer test":
            return self.answer(401, {"message": "Requires authentication"})
        if path.path == "/repos/o/r/releases/tags/v0.24.0":
            return self.answer(200, {"id": 7, "html_url": f"{gh.base}/o/r/releases/tag/v0.24.0", "upload_url": f"{gh.base}/up{{?name,label}}", "immutable": gh.immutable})
        if path.path == "/repos/o/r/releases/7/assets":
            return self.answer(200, [gh.shown(f) for f in gh.files.values()])
        if path.path == "/up":
            name = urllib.parse.parse_qs(path.query)["name"][0]
            if gh.named(name):
                return self.answer(422, {"message": "already_exists"})
            gh.add(name, sent)
            return self.answer(201, {})
        if m := re.fullmatch(r"/repos/o/r/releases/assets/(\d+)", path.path):
            f = gh.files.get(int(m[1]))
            if not f:
                return self.answer(404, {"message": "Not Found"})
            if self.command == "DELETE":
                del gh.files[f["id"]]
                return self.answer(204)
            name = json.loads(sent)["name"]
            if gh.named(name) not in (None, f):
                return self.answer(422, {"message": "already_exists"})
            f["name"] = name
            return self.answer(200, gh.shown(f))
        self.answer(404, {"message": "Not Found"})

    do_GET = do_POST = do_PATCH = do_DELETE = handle_any


class Publishing(unittest.TestCase):
    def setUp(self):
        self.gh = GitHub()
        threading.Thread(target=self.gh.serve_forever, daemon=True).start()
        self.addCleanup(self.gh.server_close)
        self.addCleanup(self.gh.shutdown)
        publish.API, publish.WAITS = self.gh.base, (0, 0, 0, 0)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.out = Path(folder.name)
        (self.out / "Mac.dmg").write_bytes(b"an image")
        (self.out / "Mac.zip").write_bytes(b"a zip")
        self.made = {"version": "0.24.0", "name": "Mac.zip", "size": 5, "sha256": hashlib.sha256(b"a zip").hexdigest(), "needs": "14.0", "image": "Mac.dmg"}
        (self.out / "macos.json").write_text(json.dumps(self.made))

    def right(self):
        """The release has everything, once, and what was there before was never touched."""
        self.assertEqual(sorted(f["name"] for f in self.gh.files.values()), ["Mac.dmg", "Mac.zip", "Setup.exe", "latest.json", "macos.json"])
        self.assertEqual({f["name"]: i for i, f in self.gh.files.items() if i <= 102}, {"latest.json": 101, "Setup.exe": 102})
        self.assertEqual(json.loads(self.gh.named("latest.json")["data"]), FEED)
        mac = json.loads(self.gh.named("macos.json")["data"])
        self.assertEqual((mac["version"], mac["name"], mac["sha256"], mac["size"], mac["needs"]), ("0.24.0", "Mac.zip", self.made["sha256"], 5, "14.0"))
        self.assertEqual(mac["url"], f"{self.gh.base}/o/r/releases/download/v0.24.0/Mac.zip")
        self.assertEqual(self.gh.named("Mac.zip")["data"], b"a zip")

    def test_a_release_gets_its_mac_version(self):
        self.assertFalse(publish.there("v0.24.0"))
        publish.publish("v0.24.0", self.out)
        self.right()
        self.assertTrue(publish.there("v0.24.0"))
        self.gh.log.clear()
        publish.publish("v0.24.0", self.out)  # and again: nothing is left to do
        self.assertEqual(self.gh.log, [])
        self.right()

    def test_a_newer_build_takes_the_place_of_the_first(self):
        publish.publish("v0.24.0", self.out)
        (self.out / "Mac.zip").write_bytes(b"b zip")
        self.made["sha256"] = hashlib.sha256(b"b zip").hexdigest()
        (self.out / "macos.json").write_text(json.dumps(self.made))
        publish.publish("v0.24.0", self.out)
        self.assertEqual(self.gh.named("Mac.zip")["data"], b"b zip")
        self.assertEqual(json.loads(self.gh.named("macos.json")["data"])["sha256"], self.made["sha256"])

    def test_uploads_that_break_off_are_sent_again(self):
        self.gh.trouble = {"POST": ["stump", None, "stump", "stump"], "DELETE": ["busy"]}
        publish.publish("v0.24.0", self.out)
        self.right()

    def test_one_that_was_stopped_in_the_middle_is_not_said_to_be_there(self):
        self.gh.trouble = {"POST": [None, None, *["busy"] * 5]}  # the app is there, what tells the Macs of it isn't
        with self.assertRaises(publish.Failed):
            publish.publish("v0.24.0", self.out)
        self.assertFalse(publish.there("v0.24.0"))
        self.assertEqual(json.loads(self.gh.named("latest.json")["data"]), FEED)
        publish.publish("v0.24.0", self.out)
        self.right()

    def test_what_is_not_this_releases_is_refused(self):
        self.made["version"] = "0.25.0"
        (self.out / "macos.json").write_text(json.dumps(self.made))
        with self.assertRaisesRegex(publish.Failed, "not v0.24.0"):
            publish.publish("v0.24.0", self.out)
        self.gh.immutable, self.made["version"] = True, "0.24.0"
        (self.out / "macos.json").write_text(json.dumps(self.made))
        with self.assertRaisesRegex(publish.Failed, "immutable"):
            publish.publish("v0.24.0", self.out)
        self.assertEqual(self.gh.log, [])


if __name__ == "__main__":
    unittest.main()
