# Changelog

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
