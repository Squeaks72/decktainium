"""End-to-end installs against a fake release API served from a temporary folder (no network)."""
import hashlib, io, json, os, stat, tarfile, tempfile, threading, unittest, zipfile
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

import tests  # noqa: F401
from decktainium import core, sources
from decktainium.install import InstallError


class Server:
    """Serves files from a folder; the test fills in releases()."""
    def __init__(self, folder):
        handler = lambda *a, **k: SimpleHTTPRequestHandler(*a, directory=folder, **k)  # noqa: E731
        SimpleHTTPRequestHandler.log_message = lambda *a: None
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.base = f"http://127.0.0.1:{self.httpd.server_port}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def stop(self):
        self.httpd.shutdown()


class Core(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.www = os.path.join(self.tmp, "www")
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(self.www)
        os.makedirs(self.home)
        self.server = Server(self.www)
        self.addCleanup(self.server.stop)
        self.rels = []
        self.enterContext(mock.patch.object(sources, "releases", side_effect=lambda *a, **k: self.rels))
        self.events = []
        self.m = core.Manager(*(os.path.join(self.tmp, d) for d in ("settings", "runtime", "logs")), self.home,
                              os.path.join(self.tmp, "decky"), emit=lambda *a: self.events.append(a))

    def publish(self, tag, files, prerelease=False, digests=True):
        assets = []
        for name, data in files.items():
            with open(os.path.join(self.www, name), "wb") as f:
                f.write(data)
            assets.append({"name": name, "url": f"{self.server.base}/{name}", "size": len(data),
                           "sha256": hashlib.sha256(data).hexdigest() if digests else ""})
        self.rels.insert(0, {"tag": tag, "name": tag, "prerelease": prerelease, "published": "", "notes": f"notes {tag}",
                             "url": "", "assets": assets})

    def add(self, **spec):
        return self.m.add(dict({"url": "https://github.com/me/tool"}, **spec))

    def test_appimage_install_update_and_rollback(self):
        self.publish("v1.0", {"Tool-1.0-aarch64.AppImage": b"one"})
        a = self.add(kind="appimage", asset="Tool-1.0-aarch64.AppImage", tag="v1.0", name="Tool")
        self.assertEqual(self.m.install(a["id"])["tag"], "v1.0")
        target = os.path.join(self.home, "Applications", "Tool.AppImage")
        self.assertEqual(open(target, "rb").read(), b"one")
        self.assertTrue(os.stat(target).st_mode & stat.S_IXUSR)

        self.publish("v1.1", {"Tool-1.1-aarch64.AppImage": b"two"})
        self.assertEqual(self.m.check(), [a["id"]])
        self.m.install(a["id"])
        self.assertEqual(open(target, "rb").read(), b"two")
        self.assertEqual(self.m.get(a["id"])["previous"], "v1.0")

        view = self.m.rollback(a["id"])
        self.assertEqual(open(target, "rb").read(), b"one")
        self.assertEqual(view["installed"], "v1.0")
        self.assertFalse(view["update"], "the version we left is skipped, not offered straight back")

    def test_checksum_mismatch_discards_the_download(self):
        self.publish("v1", {"tool": b"real"})
        self.rels[0]["assets"][0]["sha256"] = "0" * 64
        a = self.add(kind="binary", asset="tool", tag="v1")
        with self.assertRaises(InstallError):
            self.m.install(a["id"])
        self.assertFalse(os.path.exists(os.path.join(self.home, ".local", "bin", "tool")))

    def test_checksum_from_a_sums_file(self):
        self.publish("v1", {"tool": b"real", "SHA256SUMS": (hashlib.sha256(b"real").hexdigest() + "  tool\n").encode()},
                     digests=False)
        a = self.add(kind="binary", asset="tool", tag="v1")
        self.assertTrue(self.m.install(a["id"])["verified"])

    def test_archive_needs_consent_then_runs_its_script(self):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as t:
            script = b"#!/bin/sh\necho installed > \"$HOME/marker\"\n"
            info = tarfile.TarInfo("proj/install.sh")
            info.size, info.mode = len(script), 0o755
            t.addfile(info, io.BytesIO(script))
        self.publish("v2", {"proj.tar.gz": buf.getvalue()})
        a = self.add(kind="archive", asset="proj.tar.gz", tag="v2")
        ask = self.m.install(a["id"])
        self.assertEqual(ask["confirm"]["script"], "install.sh")
        self.assertIn("marker", ask["confirm"]["preview"])
        self.assertFalse(os.path.exists(os.path.join(self.home, "marker")), "nothing runs before consent")
        self.assertTrue(self.m.install(a["id"], "v2", True)["done"])
        self.assertEqual(open(os.path.join(self.home, "marker")).read().strip(), "installed")

    def test_unsafe_zip_is_refused(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("../escape.sh", "echo hi")
        self.publish("v1", {"bad.zip": buf.getvalue()})
        a = self.add(kind="archive", asset="bad.zip", tag="v1")
        with self.assertRaises(InstallError):
            self.m.install(a["id"])

    def test_prereleases_are_ignored_unless_wanted(self):
        self.publish("v1.0", {"tool": b"1"})
        self.publish("v1.1-beta1", {"tool": b"2"}, prerelease=True)
        a = self.add(kind="binary", asset="tool", tag="v1.0", adopt=True, adoptTag="v1.0")
        self.assertEqual(self.m.check(), [])
        self.m.change(a["id"], {"prerelease": True})
        self.assertEqual(self.m.check(), [a["id"]])

    def test_token_is_private_and_never_in_state(self):
        token = "ghp_" + "x" * 36  # secret-scan: allow (fake test token)
        self.m.set_token(token)
        path = os.path.join(self.tmp, "settings", "github-token")
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertNotIn(token, json.dumps(self.m.state()))
        self.assertTrue(self.m.state()["hasToken"])
        self.m.set_token("")
        self.assertFalse(os.path.exists(path))

    def test_self_is_tracked(self):
        self.m.ensure_self("0.1.0")
        me = self.m.state()["apps"][0]
        self.assertEqual((me["owner"], me["repo"], me["installed"]), ("Squeaks72", "decktainium", "v0.1.0"))
        self.m.ensure_self("0.1.0")
        self.assertEqual(len(self.m.apps), 1)


if __name__ == "__main__":
    unittest.main()
