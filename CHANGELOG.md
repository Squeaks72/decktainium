# Changelog

## 0.3.0

- New kind **Flatpak app**: an app from Flathub or another Flatpak remote, tracked by its app id, in the user's or
  the system's installation. *Add a project → Flatpak app…* lists the installed apps (or takes an app id) and finds
  where each one is installed and which remote it came from. An app that is not installed yet can be installed from
  a remote that has it.
- Updates are checked with `flatpak remote-info` against the app's own remote, and installed with
  `flatpak update --noninteractive -y`. A new build counts as an update even when its version number did not change.
  *Notify* / *update automatically*, skip, pause and roll back (to the previous commit) work as for other projects.
- System-wide apps: when flatpak needs an administrator to update one, Decktainium says so (and notifies, for
  automatic updates) instead of failing silently.
- Updates made outside Decktainium (Discover, a terminal) are noticed at the next check.
- Flatpak apps can have **Add to my Steam library**: the entry runs `flatpak run <app id>`, is named after the app,
  and is removed with the project or when the option is turned off.

## 0.2.0

- **Add to my Steam library** can be turned on when you add or adopt a project, not only in its settings. It is offered
  only for kinds Steam can start: AppImage, program, Flatpak bundle, and Android app where Lepton is available.
- The entry Decktainium made follows updates: a new install path, a new Flatpak app id (also after automatic updates)
  or a renamed project. A name or launch option you set in Steam is kept.
- Removing a project removes the entry Decktainium made for it, even when you keep the file. So does changing the
  project to a kind Steam cannot start.
- Adopted Flatpak bundles get their app id from the installed apps, so they can have an entry too.
- Launch options fall back to `SetAppLaunchOptions` on Steam clients without `SetShortcutLaunchOptions`.

## 0.1.0

- First release: install and update AppImages, Decky plugins, Android apps, Flatpak bundles, install-script archives,
  programs and plain downloads from GitHub, Forgejo/Gitea and plain links. Includes checksums, rollback, GitHub
  rate-limit protection, Steam notifications, and an optional Steam library entry per project.
