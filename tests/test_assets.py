import unittest, unittest.mock

import tests  # noqa: F401  (sets up the import path)
from decktainium import assets, sources, versions


def A(name, size=1000, sha=""):
    return {"name": name, "url": f"https://example.invalid/{name}", "size": size, "sha256": sha}


class Versions(unittest.TestCase):
    def test_ordering(self):
        order = ["v1.0.0-beta.4", "v1.0.0-beta.39", "v1.0.0-rc1", "v1.0.0", "v1.2.9", "v1.2.10", "2.0"]
        self.assertEqual(sorted(reversed(order), key=versions.key), order)

    def test_newer(self):
        self.assertTrue(versions.newer("v1.2.1", "1.2.0"))
        self.assertFalse(versions.newer("v1.2.1", "v1.2.1"))
        self.assertTrue(versions.newer("v0.1", None))
        self.assertFalse(versions.newer("", "v1"))

    def test_arch_suffix_is_not_a_prerelease(self):
        self.assertFalse(versions.is_prerelease_tag("v2.0-arm64"))
        self.assertTrue(versions.is_prerelease_tag("v2.0-beta1"))


class Repo(unittest.TestCase):
    def test_parse(self):
        for url in ("https://github.com/FabianZettl/armadalive", "github.com/FabianZettl/armadalive/releases/latest",
                    "FabianZettl/armadalive", "https://github.com/FabianZettl/armadalive.git"):
            self.assertEqual(sources.parse_repo(url), ("github.com", "FabianZettl", "armadalive"), url)
        self.assertEqual(sources.parse_repo("https://codeberg.org/a/b"), ("codeberg.org", "a", "b"))
        for bad in ("", "https://github.com/onlyowner", "not a url at all"):
            with self.assertRaises(sources.SourceError):
                sources.parse_repo(bad)


class Tls(unittest.TestCase):
    def test_context_trusts_some_certificate_authorities(self):
        sources.ssl_context.cache_clear()
        with unittest.mock.patch("ssl.SSLContext.cert_store_stats", return_value={"x509_ca": 0}):
            ctx = sources.ssl_context()      # behaves like Decky's bundled Python: no CAs by default
        sources.ssl_context.cache_clear()
        self.assertGreater(len(ctx.get_ca_certs()), 0)
        self.assertEqual(ctx.verify_mode, __import__("ssl").CERT_REQUIRED)


class Picking(unittest.TestCase):
    def test_arm64_appimage_beats_x86(self):
        rel = [A("Eden-x86_64.AppImage"), A("Eden-aarch64.AppImage"), A("Eden-aarch64.AppImage.zsync"), A("source.tar.gz")]
        self.assertEqual(assets.pick(rel, arch="aarch64")["name"], "Eden-aarch64.AppImage")

    def test_foreign_only_release_has_nothing(self):
        self.assertIsNone(assets.pick([A("tool-windows-x64.exe"), A("tool-x86_64.AppImage")], arch="aarch64"))

    def test_checksums_and_signatures_are_never_picked(self):
        names = [c["name"] for c in assets.candidates([A("SHA256SUMS.txt"), A("app.zip.sha256"), A("app.zip.sig"),
                                                       A("app.zip")], arch="aarch64")]
        self.assertEqual(names, ["app.zip"])

    def test_kinds(self):
        self.assertEqual(assets.guess_kind("Ludo-v1.0.0-beta.39-decky.zip"), "decky")
        self.assertEqual(assets.guess_kind("armadalive.tar.gz"), "archive")
        self.assertEqual(assets.guess_kind("PokeDaisy.apk"), "apk")
        self.assertEqual(assets.guess_kind("gh_linux_arm64"), "binary")
        self.assertEqual(assets.guess_kind("app.flatpak"), "flatpak")
        self.assertEqual(assets.guess_kind("forgejo-17.0.3-linux-arm64"), "binary")
        self.assertEqual(assets.guess_kind("manual.pdf"), "file")

    def test_apk_prefers_arm64_build(self):
        rel = [A("app-x86_64.apk"), A("app-universal.apk"), A("app-arm64-v8a.apk")]
        self.assertEqual(assets.pick(rel, arch="aarch64")["name"], "app-arm64-v8a.apk")

    def test_saved_pattern_follows_new_versions(self):
        pat = assets.pattern_for("Ludo-v1.0.0-beta.39-decky.zip", "v1.0.0-beta.39")
        later = [A("Ludo-v1.0.0-beta.40-decky.zip"), A("Ludo-v1.0.0-beta.40-x86_64.AppImage")]
        self.assertEqual(assets.pick(later, pattern=pat, kind="decky")["name"], "Ludo-v1.0.0-beta.40-decky.zip")

    def test_pattern_for_versionless_names(self):
        pat = assets.pattern_for("armadalive.tar.gz", "v1.2.1")
        self.assertEqual(assets.pick([A("armadalive.tar.gz"), A("armadalive.tar.gz.sha256")], pattern=pat)["name"],
                         "armadalive.tar.gz")


class Checksums(unittest.TestCase):
    H = "a" * 64

    def test_formats(self):
        self.assertEqual(assets.find_sha256(f"{self.H}  app.zip\n{'b' * 64}  other.zip", "app.zip"), self.H)
        self.assertEqual(assets.find_sha256(f"{self.H} *dist/app.zip", "app.zip"), self.H)
        self.assertEqual(assets.find_sha256(f"SHA256 (app.zip) = {self.H}", "app.zip"), self.H)
        self.assertEqual(assets.find_sha256(self.H, "app.zip"), self.H)
        self.assertIsNone(assets.find_sha256(f"{self.H}  other.zip", "app.zip"))

    def test_sources_most_specific_first(self):
        rel = [A("SHA256SUMS"), A("app.zip"), A("app.zip.sha256"), A("app.zip.sig")]
        self.assertEqual([a["name"] for a in assets.checksum_sources(rel, "app.zip")], ["app.zip.sha256", "SHA256SUMS"])


if __name__ == "__main__":
    unittest.main()
