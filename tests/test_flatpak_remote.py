"""Flatpak apps installed from a remote, tracked by app id, against a fake `flatpak` command (tests/fake_flatpak.py)."""
import json, os, sys, unittest

import tests  # noqa: F401
from decktainium import core, flatpaks, shortcuts
from decktainium.install import InstallError
from tests import test_core
from tests.test_shortcuts import write_shortcuts

APP = "io.github.ramazankara.nightjar"
C1, C2, C3 = "1" * 64, "2" * 64, "3" * 64


class FlatpakRemote(unittest.TestCase):
    setUp_core = test_core.Core.setUp

    def setUp(self):
        self.setUp_core()
        bin_dir = os.path.join(self.home, ".local", "bin")          # first on the PATH flatpak is run with
        os.makedirs(bin_dir)
        fake = os.path.join(bin_dir, "flatpak")
        with open(fake, "w") as f:
            f.write(f"#!{sys.executable}\nimport sys\nsys.path.insert(0, {os.path.dirname(__file__)!r})\n"
                    "import fake_flatpak\nfake_flatpak.main(sys.argv[1:])\n")
        os.chmod(fake, 0o755)
        self.world = {
            "user": {"apps": {APP: {"name": "Nightjar", "version": "8.2.1", "branch": "stable", "arch": "x86_64",
                                    "origin": "nightjar", "commit": C1}},
                     "remotes": {"nightjar": {"options": "user", "apps": {APP: self.build("8.2.1", C1)}},
                                 "flathub": {"options": "user", "apps": {
                                     "org.example.Tool": dict(self.build("2.0", C3), name="Tool")}}}},
            "system": {"apps": {"org.example.Sys": {"name": "Sys", "version": "1.0", "branch": "stable",
                                                    "arch": "x86_64", "origin": "flathub", "commit": C1}},
                       "remotes": {"flathub": {"options": "system", "apps": {
                           "org.example.Sys": dict(self.build("1.1", C2), name="Sys")}}}},
            "deny": ["system"],
        }
        self.save_world()

    @staticmethod
    def build(version, commit, history=()):
        return {"name": "Nightjar", "version": version, "branch": "stable", "arch": "x86_64", "commit": commit,
                "history": [{"version": v, "commit": c} for v, c in history]}

    def save_world(self):
        with open(os.path.join(self.home, "fake-flatpak.json"), "w") as f:
            json.dump(self.world, f)

    def load_world(self):
        with open(os.path.join(self.home, "fake-flatpak.json")) as f:
            self.world = json.load(f)
        return self.world

    def publish_remote(self, version, commit, history=()):
        self.load_world()
        self.world["user"]["remotes"]["nightjar"]["apps"][APP] = self.build(version, commit, history)
        self.save_world()

    def track(self, **spec):
        return self.m.add(dict({"kind": core.REMOTE, "appId": APP}, **spec))

    # ------------------------------------------------------------------ picker and lookup
    def test_picker_lists_both_installations(self):
        apps = {(a["id"], a["installation"]): a for a in self.m.flatpak_choices()}
        self.assertEqual(set(apps), {(APP, "user"), ("org.example.Sys", "system")})
        self.assertEqual((apps[APP, "user"]["origin"], apps[APP, "user"]["version"]), ("nightjar", "8.2.1"))
        self.assertFalse(apps[APP, "user"]["tracked"])
        self.track()
        self.assertTrue(next(a for a in self.m.flatpak_choices() if a["id"] == APP)["tracked"])

    def test_lookup_finds_installation_origin_and_remote_build(self):
        self.publish_remote("8.2.2", C2)
        info = self.m.inspect_flatpak(APP)
        self.assertEqual((info["installed"], info["installation"], info["remote"], info["name"]),
                         (True, "user", "nightjar", "Nightjar"))
        self.assertEqual((info["version"], info["latest"]), ("8.2.1", "8.2.2"))
        self.assertTrue(info["steam"])
        with self.assertRaises(ValueError):
            self.m.inspect_flatpak("not an id")

    def test_lookup_of_an_app_that_is_not_installed_names_the_remotes(self):
        info = self.m.inspect_flatpak("org.example.Tool")
        self.assertFalse(info["installed"])
        self.assertEqual(info["choices"], [{"remote": "flathub", "installation": "user", "version": "2.0"}])
        with self.assertRaises(ValueError):
            self.m.inspect_flatpak("org.example.Nowhere")

    # ------------------------------------------------------------------ tracking, checking, updating
    def test_adopt_check_and_update_with_flatpak(self):
        a = self.track(steam=True)
        self.assertEqual((a["kind"], a["name"], a["installed"], a["flatpakInstallation"], a["flatpakRemote"]),
                         (core.REMOTE, "Nightjar", "8.2.1", "user", "nightjar"))
        self.assertTrue(a["steam"])
        self.assertIn("nightjar", a["url"])
        with self.assertRaises(ValueError):
            self.track()

        self.assertEqual(self.m.check(a["id"])["updates"], [])
        self.publish_remote("8.2.2", C2)
        self.m.get(a["id"])["checked"] = 0
        self.assertEqual(self.m.check(a["id"])["updates"], [a["id"]])
        v = self.m.view(self.m.get(a["id"]))
        self.assertEqual((v["latest"], v["tags"]), ("8.2.2", ["8.2.2"]))

        r = self.m.install(a["id"], "8.2.2")
        self.assertEqual(r["tag"], "8.2.2")
        log = self.load_world()["log"]
        self.assertIn(["update", "--user", "--noninteractive", "-y", f"app/{APP}/x86_64/stable"], log)
        v = self.m.view(self.m.get(a["id"]))
        self.assertEqual((v["installed"], v["previous"], v["update"], v["canRollback"]), ("8.2.2", "8.2.1", False, True))
        self.assertIn(("installed", a["id"], "Nightjar", "8.2.2"), self.events)

    def test_new_build_with_the_same_version_is_an_update(self):
        a = self.track()
        self.publish_remote("8.2.1", C2)
        self.m.check(a["id"])
        v = self.m.view(self.m.get(a["id"]))
        self.assertTrue(v["update"])
        self.assertEqual(v["latest"], "8.2.1 (2222222)")
        self.m.change(a["id"], {"skip": v["latest"]})
        self.assertFalse(self.m.view(self.m.get(a["id"]))["update"], "skipping works on flatpak builds too")

    def test_update_made_outside_decktainium_is_noticed(self):
        a = self.track()
        self.publish_remote("8.2.2", C2)
        self.m.check(a["id"])
        self.load_world()["user"]["apps"][APP].update(version="8.2.2", commit=C2)   # updated in Discover
        self.save_world()
        self.m.get(a["id"])["checked"] = 0
        self.assertEqual(self.m.check(a["id"])["updates"], [])
        self.assertEqual(self.m.get(a["id"])["installed"], "8.2.2")

    def test_auto_policy_candidates_and_pause(self):
        a = self.track(policy="auto")
        self.publish_remote("8.2.2", C2)
        self.m.check(a["id"])
        self.assertEqual(self.m.auto_candidates(), [a["id"]])
        self.m.change(a["id"], {"pinned": True})
        self.assertEqual(self.m.auto_candidates(), [])

    def test_rollback_moves_to_the_previous_commit(self):
        a = self.track()
        self.publish_remote("8.2.2", C2, history=[("8.2.1", C1)])
        self.m.check(a["id"])
        self.m.install(a["id"])
        v = self.m.rollback(a["id"])
        self.assertEqual((v["installed"], v["previous"], v["skip"]), ("8.2.1", "8.2.2", "8.2.2"))
        self.assertIn(["update", "--user", "--noninteractive", "-y", f"--commit={C1}", f"app/{APP}/x86_64/stable"],
                      self.load_world()["log"])
        self.assertEqual(self.load_world()["user"]["apps"][APP]["commit"], C1)

    def test_system_installation_that_needs_an_administrator_says_so(self):
        a = self.m.add({"kind": core.REMOTE, "appId": "org.example.Sys"})
        self.assertEqual(a["flatpakInstallation"], "system")
        self.m.check(a["id"])
        self.assertTrue(self.m.view(self.m.get(a["id"]))["update"])
        with self.assertRaises(InstallError) as e:
            self.m.install(a["id"])
        self.assertIn("administrator", str(e.exception))
        self.assertIn("sudo flatpak update org.example.Sys", str(e.exception))
        self.assertEqual(self.m.get(a["id"])["installed"], "1.0", "nothing changed")
        self.assertFalse(self.m.job_lock.locked())

    def test_unreachable_remote_is_the_projects_error(self):
        a = self.track()
        self.load_world()["user"]["remotes"].pop("nightjar")
        self.save_world()
        self.m.check(a["id"])
        self.assertIn("nightjar", self.m.get(a["id"])["error"])

    def test_app_not_installed_yet_is_installed_from_the_chosen_remote(self):
        with self.assertRaises(ValueError):
            self.m.add({"kind": core.REMOTE, "appId": "org.example.Tool"})       # no remote given
        a = self.m.add({"kind": core.REMOTE, "appId": "org.example.Tool", "remote": "flathub", "installation": "user"})
        self.assertEqual(a["installed"], "")
        self.m.check(a["id"])
        self.assertTrue(self.m.view(self.m.get(a["id"]))["update"])
        self.assertEqual(self.m.install(a["id"])["tag"], "2.0")
        self.assertIn(["install", "--user", "--noninteractive", "-y", "flathub", "org.example.Tool"],
                      self.load_world()["log"])
        self.assertTrue(self.m.get(a["id"])["verified"])
        self.assertIn("flathub.org/apps/org.example.Tool", self.m.view(self.m.get(a["id"]))["url"])

    def test_kind_and_installed_version_cannot_be_changed(self):
        a = self.track()
        for change in ({"kind": "appimage"}, {"installed": "1.0"}):
            with self.assertRaises(ValueError):
                self.m.change(a["id"], change)

    # ------------------------------------------------------------------ Steam library entry
    def test_steam_entry_runs_the_app_and_follows_a_rename(self):
        a = self.track(steam=True)
        spec = self.m.shortcut_plan(a["id"])["spec"]
        self.assertEqual(spec["exe"], "/usr/bin/flatpak")
        self.assertTrue(spec["launchOptions"].endswith(f"run {APP}"))
        self.assertEqual(spec["name"], "Nightjar")
        write_shortcuts(self.home, [{"appid": 42, "name": "Nightjar", "exe": "/usr/bin/flatpak", "options": f"run {APP}"}])
        self.assertEqual(self.m.shortcut_plan(a["id"])["existing"], 42, "an entry the user made is reused")
        self.m.set_shortcut(a["id"], 42, True, spec)
        self.m.change(a["id"], {"name": "Nightjar Stream"})
        self.assertEqual(self.m.shortcut_plan(a["id"])["changes"], {"name": "Nightjar Stream"})
        self.publish_remote("8.2.2", C2)
        self.m.check(a["id"])
        self.m.install(a["id"])
        self.assertEqual(set(self.m.shortcut_plan(a["id"])["changes"]), {"name"}, "an update changes nothing else")

    def test_kind_is_offered_steam_entries(self):
        self.assertIn(core.REMOTE, shortcuts.KINDS)
        self.assertEqual(shortcuts.supported({"kind": core.REMOTE}), "")

    def test_no_flatpak_on_the_system(self):
        os.remove(os.path.join(self.home, ".local", "bin", "flatpak"))
        self.assertEqual(flatpaks.installed(self.home), [])
        with self.assertRaises(ValueError):
            self.m.inspect_flatpak(APP)


class Parsing(unittest.TestCase):
    def test_same_commit_compares_short_and_long_forms(self):
        self.assertTrue(flatpaks.same_commit("abcdef123456", "abcdef1234567890" * 4))
        self.assertFalse(flatpaks.same_commit("", ""))
        self.assertFalse(flatpaks.same_commit("abc", "abd"))

    def test_info_fields(self):
        f = flatpaks._fields("Nightjar - Game streaming\n\n          ID: x.y.z\n     Version: 8.2.1\n      Commit: c0ffee\n")
        self.assertEqual((f["title"], f["version"], f["commit"]), ("Nightjar", "8.2.1", "c0ffee"))


if __name__ == "__main__":
    unittest.main()
