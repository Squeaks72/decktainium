# Decktainium

Install and update apps, plugins and tools straight from **GitHub** and **Forgejo/Gitea** (e.g. Codeberg) releases and
from **Flatpak remotes** (Flathub or any other), from Gaming Mode. It works like [Obtainium](https://github.com/ImranR98/Obtainium) on Android, but runs as a
[Decky Loader](https://github.com/SteamDeckHomebrew/decky-loader) plugin.

Paste a repository link, pick the release file, and Decktainium keeps it up to date. It was built on an AYN Thor running
Armada OS (aarch64), and also works on x86_64 SteamOS-like systems.

## What it can install

| Kind | What happens on install / update | Rollback |
| --- | --- | --- |
| AppImage | Saved to `~/Applications/<Name>.AppImage` (or your path), made executable | ✓ previous file kept |
| Decky plugin | Handed to Decky's own installer as a verified local zip; Decky shows its usual prompt | – |
| Android app (APK) | Replaces the APK file; Armada's Lepton reinstalls it at the next launch | ✓ |
| Flatpak bundle | `flatpak install --user --bundle` | – |
| Flatpak app (from a remote) | `flatpak update --noninteractive -y <app>` in the app's own installation | ✓ previous commit |
| Archive + install script | Unpacked, then its `install.sh` (or a command you set) runs **after you have read it** | ✓ re-runs the previous release's installer |
| Program | Saved to `~/.local/bin/<name>`, made executable | ✓ |
| Download only | Saved where you choose | ✓ |

Decktainium picks the right file for your CPU automatically (arm64 over x86_64, never Windows/macOS builds, checksums or
signatures). You can override the choice, and the pattern keeps matching in later releases.

## Where projects can come from

- **GitHub, Codeberg and other Forgejo/Gitea hosts**: paste the project link (`github.com/owner/project`).
- **A release list** hosted anywhere, in GitHub's JSON format (for example `https://example.com/api/releases.json`).
- **A download link that always serves the newest build** (for example a package registry's "latest" link). Each new
  build counts as an update; its version is the one in the file name, or else the date the server gives for the file.

Android apps (for Lepton) are checked before they replace the installed APK: the download must be the same app, and not
an older version.

## Flatpak apps from a remote

Apps installed from Flathub or another Flatpak remote (for example one an app's developer publishes) are tracked by
their app id rather than by a release page. Choose *Add a project → Flatpak app…*, then pick an installed app or type
its id. Decktainium reads where it is installed (your user or the system) and the remote it came from. An app that is
not installed yet can be installed from any remote on the device that has it.

- **Checks** ask the app's own remote (`flatpak remote-info`) which build it has now. A new build is an update even
  when its version number stayed the same; it is then shown with the start of its commit, like `8.2.1 (3f2a9c1)`.
- **Updates** run `flatpak update --noninteractive -y <app>` in the app's installation, by hand or automatically.
- **System-wide apps** may need an administrator to update. When flatpak refuses, the project shows why and an
  automatic update sends a notification, with the command to run in Desktop Mode.
- **Rollback** goes back to the previous commit, if the remote still has it.
- **Updated elsewhere?** If Discover or a terminal updated the app, the next check notices it.
- Pre-releases, download patterns and older versions do not apply: flatpak picks the build.

## GitHub rate limits

Without a token GitHub allows 60 API requests an hour, with a token 5000. Decktainium:

- shows the remaining budget and its reset time in the panel and in Settings;
- sends conditional requests (ETags), so an unchanged release list costs nothing with a token;
- does not ask about a project again if it was checked in the last minute;
- paces bulk checks, and stops them 6 requests before the limit so installs still work;
- after GitHub refuses a request, sends nothing more until GitHub's reset time.

Projects the Armada Store keeps up to date are refused, so the two never fight over the same file.

## Updates

- **Checks:** Decktainium checks every 12 hours by default, and whenever you press *Check for updates*. It shows a notification when something is new.
- **Notify or automatic:** each project is set to *notify* (the default) or *update automatically*. For install-script
  projects, automatic updates run the new script without asking, so only turn that on for projects you trust.
- **Verification:** downloads are checked against the release's SHA-256 when the release publishes one, either GitHub's
  asset digest or a `.sha256` / `SHA256SUMS` file. A mismatch is discarded.
- **Version control:** you can skip a version, pause updates for an app, install a specific older version, or roll back
  to the previous one.
- **Self-update:** Decktainium tracks its own repository, so it updates itself the same way.

## Steam library entries

Turn on **Add to my Steam library** for a project, either when you add it or later in its settings. Decktainium then
keeps an entry for it in your Steam library. This works for AppImages, programs, Flatpak bundles, Flatpak apps from a
remote and Android apps (through Lepton). Decky plugins, install-script archives and plain downloads have nothing Steam can start, so they
don't get the option. The setting is off by default.

- **When it is added:** once the app is installed, or straight away if you adopt an app that is already installed.
  Decktainium uses Steam's own API, so Steam can keep running.
- **Kept right:** after every update, including automatic ones in the background, the entry still opens the app. If
  the install path changes, the Flatpak's app id changes or you rename the project, the entry follows. A name or
  launch option you change in Steam stays as you set it.
- **No duplicates:** Decktainium remembers the entry it made. If you already have an entry for the same file, it
  reuses that one.
- **Removed:** turning the option off or removing the project deletes the entry Decktainium made. Your own entries
  are never deleted, only forgotten. If you delete the entry in Steam, Decktainium takes that as your choice and
  turns the option off.
- **Launching:** Flatpak entries run `flatpak run <app id>` and are named after the app. When you adopt a Flatpak
  bundle, Decktainium finds its app id among the installed apps. On ArmadaOS entries launch through `armada-game-launch`, like the Armada Store's, so
  per-game settings apply.
- **No artwork:** Decktainium doesn't set any, because SteamGridDB needs an API key. Steam shows its default
  tiles, and you can set artwork yourself in Steam.

## Privacy and security

- **Permissions:** the backend runs as your user, not root. Everything it installs goes into your home folder, except
  updates to system-wide Flatpak apps, which flatpak makes only when your user is allowed to.
- **Network:** it talks only to the release hosts you add and their download servers, and through `flatpak` to the
  remotes of the Flatpak apps you track.
- **No telemetry:** nothing is sent anywhere else.
- **GitHub token (optional):** you only need one if you track many projects, because GitHub allows 60 unauthenticated
  checks an hour. A token stays on the device, in Decky's settings folder for the plugin, with mode 600. It is never
  logged and never sent to the UI.

## Install

1. Download `Decktainium-vX.Y.Z.zip` from the [latest release](https://github.com/Squeaks72/decktainium/releases/latest).
2. In Decky, go to *Settings → Developer → Install Plugin from ZIP File*. Alternatively, use *Install Plugin from URL*
   with the zip's download link.

## Development

```sh
pnpm install
pnpm test            # Python unit tests + TypeScript type check
pnpm package         # build dist/ and out/Decktainium-vX.Y.Z.zip
ln -sf ../../scripts/secret-scan.py .git/hooks/pre-commit   # refuse commits that contain tokens or private data
```

The backend (`main.py`, `py_modules/decktainium/`) uses only the Python standard library. `core.py` has no Decky imports,
so it is tested on its own, including full installs against a local fake release server.

## License

MIT
