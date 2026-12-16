"""Link sources: a fixed download link and a release list hosted anywhere, served locally (no network)."""
import json, os, tempfile, threading, time, unittest
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import tests  # noqa: F401
from decktainium import core, install, sources
from decktainium.install import InstallError


class Handler(SimpleHTTPRequestHandler):
    """Static files, plus /latest/<name>, which redirects to a content-addressed blob like package registries do."""
    def do_GET(self):
        if self.path.startswith("/latest/"):
            name = self.path.rsplit("/", 1)[-1]
            self.send_response(303)
            self.send_header("Location", f"/blobs/{name}?response-content-disposition=inline%3B%20filename%3D{name}")
            self.end_headers()
            return
        if self.path.startswith("/blobs/"):
            self.path = "/" + self.path.split("/")[2].split("?")[0]
        super().do_GET()

    def log_message(self, *a):
        pass


class Links(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.www, self.home = os.path.join(self.tmp, "www"), os.path.join(self.tmp, "home")
        os.makedirs(self.www)
        os.makedirs(self.home)
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), lambda *a, **k: Handler(*a, directory=self.www, **k))
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.shutdown)
        self.base = f"http://127.0.0.1:{httpd.server_port}"
        self.m = core.Manager(*(os.path.join(self.tmp, d) for d in ("settings", "runtime", "logs")), self.home,
                              os.path.join(self.tmp, "decky"), emit=lambda *a: None)

    def put(self, name, data, mtime=None):
        path = os.path.join(self.www, name)
        with open(path, "wb") as f:
            f.write(data)
        if mtime:
            os.utime(path, (mtime, mtime))

    def test_repository_pages_are_not_links(self):
        for url in ("Squeaks72/decktainium", "github.com/o/r", "https://github.com/o/r/releases",
                    "https://codeberg.org/o/r/releases/download/v1/x.zip", "https://git.eden-emu.dev/eden-emu/eden"):
            self.assertFalse(sources.is_link(url), url)
        for url in ("https://git.unom.io/api/packages/unom/generic/app/latest/app.apk",
                    "https://example.com/api/releases/v1/releases.json", "https://example.com/app.apk",
                    "example.com/download?id=3"):
            self.assertTrue(sources.is_link(url), url)

    def test_fixed_download_link(self):
        self.put("my-app.apk", b"build one", mtime=1_800_000_000)
        info = self.m.inspect(f"{self.base}/latest/my-app.apk")
        self.assertEqual((info["linkType"], info["name"]), ("file", "my-app"))
        rel = info["releases"][0]
        self.assertEqual(rel["assets"][0]["name"], "my-app.apk", "the name comes from the redirect, not the blob")
        self.assertEqual(info["suggestion"]["kind"], "apk")

        a = self.m.add({"link": info["link"], "linkType": "file", "name": "My App", "kind": "apk",
                        "asset": "my-app.apk", "tag": rel["tag"], "target": "~/Android/my-app.apk"})
        self.m.install(a["id"])
        target = os.path.join(self.home, "Android", "my-app.apk")
        self.assertEqual(open(target, "rb").read(), b"build one")
        self.assertFalse(self.m.check(a["id"])["updates"])

        self.put("my-app.apk", b"build two", mtime=1_800_090_000)
        self.m.get(a["id"])["checked"] = 0
        self.assertEqual(self.m.check(a["id"])["updates"], [a["id"]], "a different build is the update")
        self.m.install(a["id"])
        self.assertEqual(open(target, "rb").read(), b"build two")

    def test_version_in_the_file_name_wins(self):
        self.put("Tool-2.3.1-aarch64.AppImage", b"x")
        self.assertEqual(sources.file_release(f"{self.base}/Tool-2.3.1-aarch64.AppImage")["tag"], "v2.3.1")

    def test_release_list_feed(self):
        self.put("tool-1.0.apk", b"one")
        self.put("tool-1.1.apk", b"two")
        feed = [{"tag_name": f"v{v}", "published_at": f"2026-12-0{d}T00:00:00Z", "body": f"notes {v}", "draft": False,
                 "prerelease": False, "assets": [{"name": f"tool-{v}.apk", "size": 3,
                                                  "browser_download_url": f"{self.base}/tool-{v}.apk"}]}
                for v, d in (("1.0", 1), ("1.1", 2))]
        self.put("releases.json", json.dumps(feed).encode())
        info = self.m.inspect(f"{self.base}/releases.json")
        self.assertEqual(info["linkType"], "feed")
        self.assertEqual(info["releases"][0]["tag"], "v1.1", "newest first, whatever order the file has")
        a = self.m.add({"link": info["link"], "linkType": "feed", "name": "Tool", "kind": "apk",
                        "asset": "tool-1.0.apk", "tag": "v1.0", "adopt": True, "adoptTag": "v1.0"})
        self.assertEqual(self.m.check(a["id"])["updates"], [a["id"]])
        self.assertEqual(self.m.get(a["id"])["notes"], "notes 1.1")

    def test_link_already_tracked(self):
        self.put("x.apk", b"x")
        spec = {"link": f"{self.base}/x.apk", "linkType": "file", "kind": "apk", "asset": "x.apk", "tag": "v1"}
        self.m.add(dict(spec, name="One"))
        with self.assertRaisesRegex(ValueError, "already tracked"):
            self.m.add(dict(spec, name="Two"))


class Apk(unittest.TestCase):
    """The APK check uses Lepton's apk-info-extractor; a stand-in reads "<id>\\n<code>" from the file."""
    def setUp(self):
        self.home = self.enterContext(tempfile.TemporaryDirectory())
        tool = os.path.join(self.home, install.APK_INFO)
        os.makedirs(os.path.dirname(tool))
        with open(tool, "w") as f:
            f.write('#!/bin/sh\ncase "$1" in --print-app-id) sed -n 1p "$2";; --print-app-version) sed -n 2p "$2";; esac\n')
        os.chmod(tool, 0o755)
        self.target = self.apk("installed.apk", "com.example.app", 5)

    def apk(self, name, app_id, code):
        path = os.path.join(self.home, name)
        with open(path, "w") as f:
            f.write(f"{app_id}\n{code}\n")
        return path

    def test_same_app_newer_or_equal_is_accepted(self):
        install.check_apk(self.apk("new.apk", "com.example.app", 6), self.target, self.home)
        install.check_apk(self.apk("same.apk", "com.example.app", 5), self.target, self.home)

    def test_other_app_older_or_broken_is_refused(self):
        for name, app_id, code, why in (("other.apk", "com.evil.app", 9, "is com.example.app"),
                                        ("old.apk", "com.example.app", 4, "older"),
                                        ("junk.apk", "", "x", "not a valid")):
            with self.assertRaisesRegex(InstallError, why):
                install.check_apk(self.apk(name, app_id, code), self.target, self.home)

    def test_without_lepton_nothing_is_checked(self):
        os.remove(os.path.join(self.home, install.APK_INFO))
        install.check_apk(self.apk("other.apk", "com.evil.app", 1), self.target, self.home)


if __name__ == "__main__":
    unittest.main()
