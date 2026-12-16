"""Steam library entries: what each kind launches, and reusing an entry the user already has."""
import os, struct, unittest
from unittest import mock

import tests  # noqa: F401
from decktainium import shortcuts
from tests import test_core


def vdf(entries):
    """A shortcuts.vdf as Steam writes it (binary KeyValues)."""
    def s(k, v):
        return b"\x01" + k.encode() + b"\0" + v.encode() + b"\0"

    def i(k, v):
        return b"\x02" + k.encode() + b"\0" + struct.pack("<i", v)
    body = b""
    for n, e in enumerate(entries):
        body += (b"\x00" + str(n).encode() + b"\0" + i("appid", e["appid"]) + s("AppName", e["name"]) +
                 s("Exe", e["exe"]) + s("StartDir", os.path.dirname(e["exe"].strip('"'))) +
                 s("LaunchOptions", e.get("options", "")) + b"\x00tags\0\x08" + b"\x08")
    return b"\x00shortcuts\0" + body + b"\x08\x08"


def write_shortcuts(home, entries, user="1234"):
    path = os.path.join(home, ".local/share/Steam/userdata", user, "config")
    os.makedirs(path, exist_ok=True)
    with open(os.path.join(path, "shortcuts.vdf"), "wb") as f:
        f.write(vdf(entries))


class Shortcuts(unittest.TestCase):
    setUp = test_core.Core.setUp
    publish = test_core.Core.publish
    add = test_core.Core.add

    def installed(self, kind="appimage", asset="Tool-1.0-aarch64.AppImage", **spec):
        self.publish("v1.0", {asset: b"one"})
        a = self.add(kind=kind, asset=asset, tag="v1.0", name="Tool", **spec)
        self.m.install(a["id"])
        return self.m.get(a["id"])

    def test_reads_steam_file_with_unsigned_appids(self):
        write_shortcuts(self.home, [{"appid": -1089, "name": "Eden", "exe": '"/x/Eden.AppImage"'}])
        (entry,) = shortcuts.steam_shortcuts(self.home)
        self.assertEqual((entry["appname"], entry["appid"]), ("Eden", 2 ** 32 - 1089))
        self.assertTrue(shortcuts.exists(2 ** 32 - 1089, self.home))

    def test_unreadable_file_means_no_entries(self):
        write_shortcuts(self.home, [])
        path = os.path.join(self.home, ".local/share/Steam/userdata/1234/config/shortcuts.vdf")
        with open(path, "wb") as f:
            f.write(b"\x00shortcuts\0\x09junk")
        self.assertEqual(shortcuts.steam_shortcuts(self.home), [])

    def test_appimage_entry_and_existing_one_is_reused(self):
        a = self.installed()
        with mock.patch.object(shortcuts, "LAUNCH_WRAPPER", "/bin/sh"):
            spec = shortcuts.launch_spec(a)
        self.assertEqual(spec["exe"], a["target"])
        self.assertEqual(spec["launchOptions"], "/usr/libexec/armada/armada-game-launch %command%")
        self.assertNotIn("compatTool", spec)

        plan = self.m.shortcut_plan(a["id"])
        self.assertEqual((plan["existing"], plan["present"]), (0, False), "nothing in Steam yet: the UI adds it")
        write_shortcuts(self.home, [{"appid": 77, "name": "My Tool", "exe": f'"{a["target"]}"'}])
        self.assertEqual(self.m.shortcut_plan(a["id"])["existing"], 77, "the user's own entry, not a second one")

        view = self.m.set_shortcut(a["id"], 77, False)
        self.assertEqual((view["steamAppId"], view["steamOwned"]), (77, False))
        plan = self.m.shortcut_plan(a["id"])
        self.assertTrue(plan["present"])
        self.assertFalse(plan["stale"], "an entry the user made is never repointed")

    def test_entry_follows_a_changed_install_path(self):
        a = self.installed()
        write_shortcuts(self.home, [{"appid": 9, "name": "Tool", "exe": f'"{a["target"]}"'}])
        self.m.set_shortcut(a["id"], 9, True)
        self.assertFalse(self.m.shortcut_plan(a["id"])["stale"])
        new = os.path.join(self.home, "Games", "Tool.AppImage")
        os.makedirs(os.path.dirname(new))
        os.rename(a["target"], new)
        self.m.change(a["id"], {"target": new})
        self.assertTrue(self.m.shortcut_plan(a["id"])["stale"])

    def test_android_app_runs_through_lepton(self):
        a = self.installed(kind="apk", asset="Tool.apk")
        with mock.patch("os.path.isdir", lambda p: p == shortcuts.ANDROID_COMPAT_TOOL_DIR or os.path.exists(p)):
            self.assertEqual(shortcuts.supported(a), "")
            self.assertEqual(shortcuts.launch_spec(a)["compatTool"], "lepton_armada")
        with mock.patch("os.path.isdir", lambda p: False):
            self.assertIn("Android", shortcuts.supported(a))

    def test_flatpak_entry_runs_the_app_the_bundle_installed(self):
        a = {"name": "Tool", "kind": "flatpak", "installed": "v1", "flatpakRef": "org.example.Tool"}
        spec = shortcuts.launch_spec(a)
        self.assertEqual(spec["exe"], "/usr/bin/flatpak")
        self.assertTrue(spec["launchOptions"].endswith("run org.example.Tool"))
        write_shortcuts(self.home, [{"appid": 5, "name": "Other", "exe": "/usr/bin/flatpak", "options": "run org.other.App"},
                                    {"appid": 6, "name": "Tool", "exe": "/usr/bin/flatpak", "options": "run org.example.Tool"}])
        self.assertEqual(shortcuts.find_existing(spec, self.home), 6)
        self.assertIsNone(shortcuts.launch_spec(dict(a, flatpakRef="")), "unknown app id: nothing to run")

    def test_kinds_without_a_program_cannot_have_one(self):
        for kind in ("decky", "archive", "file"):
            self.assertTrue(shortcuts.supported({"kind": kind}))
        self.publish("v1.0", {"Tool-1.0-aarch64.AppImage": b"one"})
        a = self.add(kind="appimage", asset="Tool-1.0-aarch64.AppImage", tag="v1.0", name="Tool")
        self.assertIsNone(self.m.shortcut_plan(a["id"])["spec"], "not installed yet: added after the install")
        self.assertTrue(self.m.change(a["id"], {"steam": True})["steam"])


if __name__ == "__main__":
    unittest.main()
