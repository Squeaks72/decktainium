"""Decktainium's model: tracked projects, update checks and installs. No Decky imports, so it can be tested alone.

Files (in the plugin's settings folder, never in the repository):
  apps.json       the tracked projects
  settings.json   check interval, notifications
  github-token    optional GitHub token, mode 0600; never logged and never sent to the UI
"""
import json, os, re, shutil, threading, time, urllib.parse

from . import assets, flatpaks, install, shortcuts, sources, versions
from .install import InstallError

SELF = {"host": "github.com", "owner": "Squeaks72", "repo": "decktainium", "name": "Decktainium", "kind": "decky",
        "deckyName": "Decktainium"}
DEFAULT_SETTINGS = {"checkHours": 12, "notify": True, "notifyAuto": True}   # notify: update available; notifyAuto: auto-updated
POLICIES = ("notify", "auto")
REMOTE = "flatpak-remote"   # a Flatpak app from a remote: tracked by app id, checked and updated by flatpak itself
RECHECK_S = 60          # a project checked this recently is not asked about again (repeated "Check now" presses)
PACE_S = 0.4            # pause between GitHub requests in a bulk check, to stay clear of GitHub's abuse limits


def slug(owner, repo):
    return re.sub(r"[^a-z0-9._-]+", "-", f"{owner}-{repo}".lower())


class Manager:
    def __init__(self, settings_dir, runtime_dir, log_dir, home, decky_home, emit=None, now=time.time):
        self.settings_dir, self.runtime_dir, self.log_dir = settings_dir, runtime_dir, log_dir
        self.home, self.decky_home = home, decky_home
        self.emit = emit or (lambda *a: None)
        self.now = now
        self.lock = threading.RLock()            # guards self.apps / files
        self.job_lock = threading.Lock()         # one download/install at a time
        self.cancel = threading.Event()
        self.prepared = {}                       # (id, tag) -> dict(root, argv): archive releases waiting for consent
        self.status = {}                         # id -> short progress text, for the UI
        for d in (settings_dir, runtime_dir, log_dir):
            os.makedirs(d, exist_ok=True)
        self.apps = self._load("apps.json", [])
        self.etags = self._load_runtime("etags.json")     # url -> {etag, data}: conditional requests
        self.paused = ""                                  # why the last check stopped early, for the UI
        self.settings = dict(DEFAULT_SETTINGS, **self._load("settings.json", {}))
        self.last_check = 0.0

    # ------------------------------------------------------------------ storage
    def _path(self, name):
        return os.path.join(self.settings_dir, name)

    def _load(self, name, default):
        try:
            with open(self._path(name)) as f:
                data = json.load(f)
            return data if isinstance(data, type(default)) else default
        except (OSError, ValueError):
            return default

    def _save(self, name, data):
        tmp = self._path(name) + ".tmp"
        with open(tmp, "w") as f:
            json.dump(data, f, indent=1)
        os.replace(tmp, self._path(name))

    def save(self):
        with self.lock:
            self._save("apps.json", self.apps)

    def _load_runtime(self, name):
        try:
            with open(os.path.join(self.runtime_dir, name)) as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_etags(self):
        known = {self._api_url(a) for a in self.apps}
        self.etags = {u: v for u, v in self.etags.items() if u in known}    # forget removed projects
        tmp = os.path.join(self.runtime_dir, "etags.json.tmp")
        with open(tmp, "w") as f:
            json.dump(self.etags, f)
        os.replace(tmp, os.path.join(self.runtime_dir, "etags.json"))

    @staticmethod
    def _api_url(a, limit=15):
        if a["host"] == "flatpak":
            return ""
        if a["host"] == "link":
            return a.get("link") or ""
        if a["host"] == "github.com":
            return f"https://api.github.com/repos/{a['owner']}/{a['repo']}/releases?per_page={limit}"
        return f"https://{a['host']}/api/v1/repos/{a['owner']}/{a['repo']}/releases?limit={limit}"

    # ------------------------------------------------------------------ Armada Store
    def store_managed(self):
        """Projects and files the Armada Store keeps up to date itself: Decktainium never takes those over."""
        try:
            with open(os.path.join(self.decky_home, "plugins", "armada-store", "catalog.json")) as f:
                apps = json.load(f).get("apps") or []
        except (OSError, ValueError, AttributeError):
            return {}
        managed = {}
        for app in apps:
            inst = app.get("install") or {}
            url = inst.get("releases") or ""
            m = re.search(r"api\.github\.com/repos/([^/]+)/([^/?]+)", url)
            if m:
                managed[("github.com", m.group(1).lower(), m.group(2).lower())] = app.get("name") or app.get("id")
            m = re.search(r"gitlab\.com/api/v4/projects/([^/]+)%2F([^/?]+)", url)
            if m:
                managed[("gitlab.com", m.group(1).lower(), m.group(2).lower())] = app.get("name") or app.get("id")
            if inst.get("filename"):
                managed[("file", os.path.join(self.home, "Applications", inst["filename"]))] = app.get("name") or app.get("id")
        return managed

    def managed_by_store(self, host, owner, repo, target=""):
        managed = self.store_managed()
        name = managed.get((host, owner.lower(), repo.lower()))
        if not name and target:
            name = managed.get(("file", os.path.normpath(target)))
        return name or ""

    def token(self):
        try:
            with open(self._path("github-token")) as f:
                return f.read().strip() or None
        except OSError:
            return None

    def set_token(self, token):
        path = self._path("github-token")
        token = (token or "").strip()
        if not token:
            install._rm(path)
            return False
        if not re.fullmatch(r"[A-Za-z0-9_]{20,255}", token):
            raise ValueError("That does not look like a GitHub token")
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(token)
        os.chmod(path, 0o600)
        return True

    def set_settings(self, changes):
        with self.lock:
            if "checkHours" in changes:
                self.settings["checkHours"] = max(1, min(168, int(changes["checkHours"])))
            for key in ("notify", "notifyAuto"):
                if key in changes:
                    self.settings[key] = bool(changes[key])
            self._save("settings.json", self.settings)
        return self.settings

    # ------------------------------------------------------------------ views
    def get(self, app_id):
        for a in self.apps:
            if a["id"] == app_id:
                return a
        raise KeyError(f"Unknown app {app_id}")

    def view(self, a):
        latest = a.get("latest") or ""
        if a["kind"] == REMOTE:                   # flatpak builds: a different commit on the remote is the update
            differs = bool(a.get("latestCommit")) and not flatpaks.same_commit(a["latestCommit"], a.get("installedCommit"))
        elif a.get("linkType") == "file":         # a fixed download link has build stamps, not versions
            differs = latest != a.get("installed")
        else:
            differs = versions.newer(latest, a.get("installed"))
        update = bool(latest) and differs and latest != a.get("skip") and not a.get("pinned")
        target = a.get("target") or ""
        if a["kind"] == REMOTE:
            rollback = bool(a.get("previous") and a.get("previousCommit") and a.get("installed"))
        else:
            rollback = bool(a.get("previous")) and (a["kind"] == "archive" or
                                                   (bool(target) and os.path.exists(target + ".previous")))
        return dict(a, update=update, status=self.status.get(a["id"], ""), kindLabel=assets.KIND_LABELS.get(a["kind"], ""),
                    canRollback=rollback, url=self._url(a),
                    steam=bool(a.get("steam")), steamAppId=a.get("steamAppId") or 0, steamOwned=bool(a.get("steamOwned")),
                    steamBlocked=shortcuts.supported(a))

    @staticmethod
    def _url(a):
        if a["kind"] == REMOTE:
            where = f"{a.get('flatpakInstallation') or 'user'} installation, remote {a.get('flatpakRemote') or '?'}"
            web = f"https://flathub.org/apps/{a['flatpakRef']}" if a.get("flatpakRemote") == "flathub" else a["flatpakRef"]
            return f"{web} ({where})"
        return a.get("link") or sources.repo_url(a["host"], a["owner"], a["repo"])

    @staticmethod
    def _why_none(a, rels):
        """Why no release can be installed, in the words that tell the user what to do."""
        if not rels:
            return "No releases published yet"
        if not a["prerelease"] and all(r["prerelease"] for r in rels):
            return "Only pre-releases are published: turn on Include pre-releases"
        return "No release has a matching download"

    def _releases(self, a, limit=15, cache=None, routine=False):
        if a["host"] == "link":
            return sources.link_releases(a["link"], a.get("linkType") or "file", cache)
        return sources.releases(a["host"], a["owner"], a["repo"], self.token(), limit=limit, cache=cache, routine=routine)

    def state(self):
        with self.lock:
            self.sync_decky()
            github_apps = sum(1 for a in self.apps if a["host"] == "github.com")
            return {"apps": [self.view(a) for a in self.apps], "settings": self.settings, "hasToken": bool(self.token()),
                    "lastCheck": self.last_check, "kinds": assets.KIND_LABELS, "paused": self.paused,
                    "github": dict(sources.GITHUB.view(), apps=github_apps,
                                   perDay=round(github_apps * 24 / self.settings["checkHours"]))}

    def sync_decky(self):
        """Decky plugins can be updated by Decky itself: read the version that is really installed."""
        for a in self.apps:
            if a["kind"] == "decky" and a.get("deckyName"):
                v = install.installed_decky_version(self.decky_home, a["deckyName"])
                if v and not (a.get("installed") and versions.key(a["installed"])[:2] == versions.key(v)[:2]):
                    a["installed"] = self._tag_for(a, v)
                elif v is None and a.get("installed") and a.get("installedBy") == "decktainium":   # removed in Decky
                    a["installed"] = ""

    def _tag_for(self, a, version):
        for tag in a.get("tags") or []:
            if versions.key(tag)[:2] == versions.key(version)[:2]:
                return tag
        return version

    # ------------------------------------------------------------------ looking up a project
    def inspect(self, url, prerelease=False):
        if sources.is_link(url):
            return self.inspect_link(url, prerelease)
        host, owner, repo = sources.parse_repo(url)
        managed = self.managed_by_store(host, owner, repo)
        if managed:
            raise ValueError(f"The Armada Store already keeps {managed} up to date, so Decktainium leaves it to the store")
        rels = sources.releases(host, owner, repo, self.token())
        return self._inspection(rels, prerelease, host=host, owner=owner, repo=repo, name=repo,
                                url=sources.repo_url(host, owner, repo))

    def inspect_link(self, url, prerelease=False):
        link_type, rels, link = sources.detect_link(url)
        host = urllib.parse.urlparse(link).hostname or "link"
        if link_type == "file" and rels:
            stem = re.sub(r"\.(apk|appimage|zip|tar\.\w+|tgz|flatpak|bin|deb|rpm|7z)$", "", rels[0]["assets"][0]["name"], flags=re.I)
            name = re.sub(r"[-_ .]+v?\d+(\.\d+)+.*$", "", stem) or stem
        else:
            parts = host.split(".")
            name = parts[-2] if len(parts) >= 2 else host
        return self._inspection(rels, prerelease, host="link", owner=host, repo=name, name=name, url=link,
                                link=link, linkType=link_type)

    def _inspection(self, rels, prerelease, **about):
        if not rels:
            raise sources.SourceError("This project has no releases to install from")
        shown = [r for r in rels if prerelease or not r["prerelease"]] or rels
        latest = shown[0]
        best = assets.pick(latest["assets"])
        return {
            **about,
            "releases": [{"tag": r["tag"], "name": r["name"], "prerelease": r["prerelease"], "published": r["published"],
                          "notes": r["notes"][:4000],
                          "assets": [dict(c, label=f"{c['name']} ({assets.KIND_LABELS[c['kind']]})")
                                     for c in assets.candidates(r["assets"])]} for r in shown],
            "suggestion": self.suggest(about["name"], best) if best else None,
            "steamKinds": [k for k in shortcuts.KINDS if not shortcuts.supported({"kind": k})],
        }

    def suggest(self, repo, asset):
        kind = asset["kind"]
        return {"asset": asset["name"], "kind": kind, "target": self.default_target(kind, repo, asset["name"]),
                "command": ""}

    def default_target(self, kind, name, asset_name=""):
        safe = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-") or "app"
        return {"appimage": f"~/Applications/{safe}.AppImage", "binary": f"~/.local/bin/{safe.lower()}",
                "apk": f"~/Applications/Android/{safe}.apk",
                "file": f"~/Downloads/{asset_name or safe}"}.get(kind, "")

    # ------------------------------------------------------------------ Flatpak apps from a remote
    def flatpak_choices(self):
        """The installed Flatpak apps, for the picker: each says whether a project already tracks it."""
        tracked = {(a.get("flatpakRef"), a.get("flatpakInstallation")) for a in self.apps if a["kind"] == REMOTE}
        return [dict(app, tracked=(app["id"], app["installation"]) in tracked) for app in flatpaks.installed(self.home)]

    def inspect_flatpak(self, app_id, installation=""):
        """An app to track by id. Installed: where from, and what its remote has now. Not installed: the remotes that
        offer it (it is installed from one of them)."""
        app_id = (app_id or "").strip()
        if not flatpaks.valid_id(app_id):
            raise ValueError("Enter a Flatpak app id, like io.github.example.App")
        steam = not shortcuts.supported({"kind": REMOTE})
        app = flatpaks.find(self.home, app_id, installation)
        if app:
            out = {"appId": app_id, "name": app["name"], "installed": True, "installation": app["installation"],
                   "remote": app["origin"], "version": flatpaks.label(app["version"], app["commit"]), "latest": "",
                   "error": "", "choices": [], "steam": steam}
            try:
                info = flatpaks.remote_info(self.home, app["installation"], app["origin"], flatpaks.ref(app))
                out["latest"] = self._latest_label(info, app)
            except sources.SourceError as e:
                out["error"] = str(e)
            return out
        found = flatpaks.locate(self.home, app_id)
        if not found:
            raise ValueError(f"{app_id} is not installed, and no Flatpak remote on this device has it")
        return {"appId": app_id, "name": found[0]["name"] or app_id.rsplit(".", 1)[-1], "installed": False,
                "installation": found[0]["installation"], "remote": found[0]["remote"], "version": "",
                "latest": flatpaks.label(found[0]["version"], found[0]["commit"]), "error": "", "steam": steam,
                "choices": [{"remote": f["remote"], "installation": f["installation"],
                             "version": flatpaks.label(f["version"], f["commit"])} for f in found]}

    @staticmethod
    def _latest_label(info, app):
        """The remote's build as a version; when it has the installed version's number but is another build, the
        commit is added so the two can be told apart."""
        latest = flatpaks.label(info["version"], info["commit"])
        if app and not flatpaks.same_commit(info["commit"], app.get("commit")) and \
                latest == flatpaks.label(app.get("version"), app.get("commit")):
            latest = f"{latest} ({info['commit'][:7]})"
        return latest

    def _add_flatpak(self, spec):
        app_id = (spec.get("appId") or "").strip()
        if not flatpaks.valid_id(app_id):
            raise ValueError("Enter a Flatpak app id, like io.github.example.App")
        installation = spec.get("installation") if spec.get("installation") in flatpaks.INSTALLATIONS else ""
        app = flatpaks.find(self.home, app_id, installation)
        if app:
            installation, remote = app["installation"], app["origin"]
        else:
            remote = (spec.get("remote") or "").strip()
            if not installation or not any(r["name"] == remote and r["installation"] == installation
                                           for r in flatpaks.remotes(self.home)):
                raise ValueError(f"{app_id} is not installed: pick the Flatpak remote to install it from")
        with self.lock:
            if any(a["kind"] == REMOTE and a.get("flatpakRef") == app_id and a.get("flatpakInstallation") == installation
                   for a in self.apps):
                raise ValueError("This Flatpak app is already tracked")
            base = slug("flatpak", app_id)
            app_key = base if not any(a["id"] == base for a in self.apps) else slug("flatpak", f"{app_id}-{installation}")
            a = {
                "id": app_key, "host": "flatpak", "owner": installation, "repo": app_id,
                "name": (spec.get("name") or (app or {}).get("name") or app_id.rsplit(".", 1)[-1]).strip()[:60],
                "kind": REMOTE, "pattern": "", "target": "", "command": "",
                "policy": spec.get("policy") if spec.get("policy") in POLICIES else "notify", "prerelease": False,
                "installed": "", "installedBy": "", "previous": "", "skip": "", "pinned": False,
                "latest": "", "tags": [], "notes": "", "releaseUrl": "", "checked": 0, "error": "", "verified": None,
                "deckyName": "", "added": self.now(),
                "flatpakRef": app_id, "flatpakInstallation": installation, "flatpakRemote": remote,
                "flatpakArch": (app or {}).get("arch", ""), "flatpakBranch": (app or {}).get("branch", ""),
                "installedCommit": "", "latestCommit": "", "previousCommit": "",
            }
            if app:
                self._read_flatpak(a, app)
                a["installedBy"] = "adopt"
            if spec.get("steam") and not shortcuts.supported(a):
                a["steam"] = True
            self.apps.append(a)
            self.save()
        return self.view(a)

    def _read_flatpak(self, a, app):
        """Take what is installed from flatpak itself: it may have been updated outside Decktainium (Discover)."""
        if not app:
            a["installed"], a["installedCommit"] = "", ""
            return
        if not flatpaks.same_commit(app["commit"], a.get("installedCommit")):
            if flatpaks.same_commit(app["commit"], a.get("latestCommit")) and a.get("latest"):
                a["installed"] = a["latest"]
            else:
                a["installed"] = flatpaks.label(app["version"], app["commit"])
            a["installedCommit"] = app["commit"]
        a["flatpakRemote"] = app["origin"] or a.get("flatpakRemote", "")
        a["flatpakArch"], a["flatpakBranch"] = app["arch"], app["branch"]

    def _flatpak_ref(self, a):
        return flatpaks.ref({"id": a["flatpakRef"], "arch": a.get("flatpakArch"), "branch": a.get("flatpakBranch")})

    def _check_flatpak(self, a):
        app = flatpaks.find(self.home, a["flatpakRef"], a.get("flatpakInstallation"))
        with self.lock:
            self._read_flatpak(a, app)
        info = flatpaks.remote_info(self.home, a["flatpakInstallation"], a["flatpakRemote"], self._flatpak_ref(a))
        with self.lock:
            a["latest"] = self._latest_label(info, app)
            a["latestCommit"] = info["commit"]
            a["tags"], a["notes"], a["releaseUrl"] = [a["latest"]], "", ""
            a["error"], a["checked"] = "", self.now()

    def _install_flatpak(self, a, tag):
        """Update the app (or install it from its remote) with flatpak; a system installation may refuse without an
        administrator, which is reported as the error."""
        if tag and a.get("latest") and tag != a["latest"] and tag != a.get("installed"):
            raise InstallError("Flatpak apps can only be updated to the newest build their remote has")
        installation, remote = a["flatpakInstallation"], a["flatpakRemote"]
        before = flatpaks.find(self.home, a["flatpakRef"], installation)
        self.status[a["id"]] = "Updating with flatpak" if before else "Installing with flatpak"
        self.emit("progress", a["id"], self.status[a["id"]])
        was = ""
        if before:
            with self.lock:
                self._read_flatpak(a, before)
                was = a["installed"]
            full = flatpaks.full_commit(self.home, installation, self._flatpak_ref(a))
            if flatpaks.same_commit(full, a["installedCommit"]):
                a["installedCommit"] = full            # a rollback needs all of it
            flatpaks.update(self.home, installation, self._flatpak_ref(a), a["flatpakRef"])
        else:
            flatpaks.install_app(self.home, installation, remote, self._flatpak_ref(a), a["flatpakRef"])
        after = flatpaks.find(self.home, a["flatpakRef"], installation)
        if not after:
            raise InstallError(f"flatpak finished, but {a['flatpakRef']} is not installed")
        verified = next((r["verified"] for r in flatpaks.remotes(self.home)
                         if r["name"] == after["origin"] and r["installation"] == installation), None)
        with self.lock:
            old_commit = a.get("installedCommit", "")
            self._read_flatpak(a, after)
            if old_commit and not flatpaks.same_commit(old_commit, after["commit"]):
                a["previousCommit"] = old_commit
        return self._installed(a, a["installed"], verified, previous=was)

    def _rollback_flatpak(self, a):
        prev, commit = a.get("previous"), a.get("previousCommit")
        if not (prev and commit):
            raise InstallError("No previous build to go back to")
        flatpaks.update(self.home, a["flatpakInstallation"], self._flatpak_ref(a), a["flatpakRef"], commit=commit)
        after = flatpaks.find(self.home, a["flatpakRef"], a["flatpakInstallation"])
        if not after or not flatpaks.same_commit(after["commit"], commit):
            raise InstallError("flatpak did not go back to the previous build")
        with self.lock:
            left, left_commit = a["installed"], a.get("installedCommit", "")
            a["installed"], a["installedCommit"] = prev, after["commit"]
            a["previous"], a["previousCommit"] = left, left_commit
            a["skip"] = left                       # don't offer the build we just left straight back
            self.save()

    # ------------------------------------------------------------------ tracking
    def add(self, spec):
        if spec.get("kind") == REMOTE:
            return self._add_flatpak(spec)
        link = (spec.get("link") or "").strip()
        if link:
            if "://" not in link:
                link = "https://" + link
            host, owner = "link", urllib.parse.urlparse(link).hostname or "link"
            repo = re.sub(r"[^\w.-]+", "-", spec.get("name") or "app").strip("-").lower() or "app"
        else:
            host, owner, repo = sources.parse_repo(spec.get("url") or f"{spec.get('host')}/{spec.get('owner')}/{spec.get('repo')}")
        kind = spec.get("kind")
        if kind not in assets.KINDS:
            raise ValueError("Pick what kind of download this is")
        flatpaks = install.flatpak_apps(self.home, "") if kind == "flatpak" and spec.get("adopt") else {}
        with self.lock:
            app_id = slug(owner, repo)
            if any(a["id"] == app_id or (link and a.get("link") == link) for a in self.apps):
                raise ValueError("This project is already tracked")
            target = spec.get("target") or ""
            managed = self.managed_by_store(host, owner, repo,
                                            install.expand(target, self.home) if target.startswith(("/", "~")) else "")
            if managed:
                raise ValueError(f"The Armada Store already keeps {managed} up to date, so Decktainium leaves it to the store")
            tag = spec.get("tag") or ""
            a = {
                "id": app_id, "host": host, "owner": owner, "repo": repo,
                "name": (spec.get("name") or repo).strip()[:60], "kind": kind,
                "pattern": spec.get("pattern") or (assets.pattern_for(spec["asset"], tag) if spec.get("asset") else ""),
                "target": spec.get("target") or self.default_target(kind, spec.get("name") or repo, spec.get("asset", "")),
                "command": spec.get("command") or "",
                "policy": spec.get("policy") if spec.get("policy") in POLICIES else "notify",
                "prerelease": bool(spec.get("prerelease")),
                "installed": "", "installedBy": "", "previous": "", "skip": "", "pinned": False,
                "latest": "", "tags": [], "notes": "", "releaseUrl": "", "checked": 0, "error": "", "verified": None,
                "deckyName": spec.get("deckyName") or "", "added": self.now(),
            }
            if link:
                a["link"] = link
                a["linkType"] = spec.get("linkType") if spec.get("linkType") in sources.LINK_TYPES else "file"
            if kind in ("archive", "decky", "flatpak"):
                a["target"] = ""
            elif a["target"]:
                a["target"] = install.expand(a["target"], self.home)
            if spec.get("adopt"):
                a["installed"], a["installedBy"] = spec.get("adoptTag") or tag, "adopt"
                ref = shortcuts.guess_flatpak(a, flatpaks) if kind == "flatpak" else ""
                if ref:                                   # what a Steam entry runs; an install records it for sure
                    a["flatpakRef"] = ref
            if spec.get("steam") and not shortcuts.supported(a):
                a["steam"] = True                         # the UI adds the entry once something is installed
            self.apps.append(a)
            self.save()
        return self.view(a)

    def ensure_self(self, version):
        """Decktainium tracks its own repository, so it updates like everything else."""
        with self.lock:
            app_id = slug(SELF["owner"], SELF["repo"])
            if not any(a["id"] == app_id for a in self.apps):
                self.apps.insert(0, {
                    "id": app_id, **SELF, "pattern": r"^Decktainium.*\.zip$", "target": "", "command": "", "policy": "notify",
                    "prerelease": False, "installed": f"v{version}" if version else "", "installedBy": "self", "previous": "",
                    "skip": "", "pinned": False, "latest": "", "tags": [], "notes": "", "releaseUrl": "", "checked": 0,
                    "error": "", "verified": None, "added": self.now()})
                self.save()

    def change(self, app_id, changes):
        allowed = {"name", "policy", "prerelease", "pinned", "skip", "pattern", "target", "command", "installed", "kind",
                   "steam"}
        with self.lock:
            a = self.get(app_id)
            for k, v in changes.items():
                if k not in allowed:
                    raise ValueError(f"Cannot change {k}")
                if k == "policy" and v not in POLICIES:
                    raise ValueError("Unknown update policy")
                if k == "kind" and v != a["kind"] and (v not in assets.KINDS or a["kind"] == REMOTE):
                    raise ValueError("Unknown kind" if v not in assets.KINDS and v != REMOTE else
                                     "A Flatpak app from a remote cannot become another kind: track it again instead")
                if k == "installed" and a["kind"] == REMOTE:
                    raise ValueError("The installed version of a Flatpak app is read from flatpak")
                if k == "target" and v and a["kind"] not in ("archive", "decky", "flatpak"):
                    v = install.expand(v, self.home)
                    if self.managed_by_store("", "", "", v):
                        raise ValueError("That file belongs to an app the Armada Store keeps up to date")
                if k == "pattern" and v:
                    re.compile(v)
                if k == "steam" and v and shortcuts.supported(dict(a, **changes)):
                    raise ValueError(shortcuts.supported(dict(a, **changes)))
                if k == "installed":
                    a["installedBy"] = "adopt"
                if k in ("prerelease", "pattern", "kind"):
                    a["checked"] = 0                 # the next check must look again, not reuse the last answer
                a[k] = v
            self.save()
            return self.view(a)

    def remove(self, app_id, uninstall=False):
        with self.lock:
            a = self.get(app_id)
            removed = []
            if uninstall and a["kind"] in ("appimage", "binary", "file", "apk") and a.get("target"):
                for p in (a["target"], a["target"] + ".previous"):
                    if os.path.exists(p):
                        install._rm(p)
                        removed.append(p)
            shutil.rmtree(os.path.join(self.runtime_dir, a["id"]), ignore_errors=True)
            self.apps = [x for x in self.apps if x["id"] != app_id]
            self.save()
            return removed

    # ------------------------------------------------------------------ checking
    def check(self, app_id=None, routine=False):
        """Look up the newest release of one app or all.

        Returns {"updates": [ids], "checked": n, "reused": n, "paused": message or ""}. A project checked within the
        last minute is not asked about again; a bulk check is paced, and stops cleanly when GitHub's budget runs low
        (the projects not reached keep their previous result).
        """
        with self.lock:
            todo = [self.get(app_id)] if app_id else list(self.apps)
        updates, checked, reused, paused, sent = [], 0, 0, "", False
        for a in todo:
            if self.now() - a.get("checked", 0) < RECHECK_S and not a.get("error"):
                reused += 1
            elif paused and a["host"] == "github.com":
                pass                                              # budget exhausted: leave the old result
            else:
                if sent and a["host"] == "github.com":
                    time.sleep(PACE_S)
                try:
                    if a["kind"] == REMOTE:
                        self._check_flatpak(a)
                        checked += 1
                        if self.view(a)["update"]:
                            updates.append(a["id"])
                        continue
                    rels = self._releases(a, cache=self.etags, routine=routine or not app_id)
                    sent = True
                    usable = [r for r in rels if (a["prerelease"] or not r["prerelease"])
                              and assets.pick(r["assets"], a.get("pattern"), a["kind"])]
                    with self.lock:
                        a["tags"] = [r["tag"] for r in rels][:30]
                        a["error"] = "" if usable else self._why_none(a, rels)
                        if usable:
                            a["latest"], a["notes"] = usable[0]["tag"], usable[0]["notes"][:8000]
                            a["releaseUrl"] = usable[0]["url"]
                        a["checked"] = self.now()
                    checked += 1
                except sources.RateLimited as e:
                    paused = str(e)
                except sources.SourceError as e:
                    with self.lock:
                        a["error"], a["checked"] = str(e), self.now()
                    checked += 1
            if self.view(a)["update"]:
                updates.append(a["id"])
        with self.lock:
            self.paused = paused
            if not app_id and not paused:
                self.last_check = self.now()
            self.save()
            self._save_etags()
        return {"updates": updates, "checked": checked, "reused": reused, "paused": paused}

    def due(self):
        if sources.GITHUB.view()["pausedUntil"]:
            return False
        return self.now() - self.last_check >= self.settings["checkHours"] * 3600

    # ------------------------------------------------------------------ installing
    def _release(self, a, tag=None):
        rels = self._releases(a, limit=30)
        pool = rels if tag else [r for r in rels if a["prerelease"] or not r["prerelease"]]
        for r in pool:
            if (not tag or r["tag"] == tag):
                asset = assets.pick(r["assets"], a.get("pattern"), a["kind"])
                if asset:
                    return r, asset
                if tag:
                    break
        raise InstallError(f"No matching download in {tag or 'the latest release'}")

    def _progress(self, a, what):
        def report(done, total):
            pct = f" {done * 100 // total}%" if total else f" {done >> 20} MB"
            self.status[a["id"]] = what + pct
            self.emit("progress", a["id"], self.status[a["id"]])
        return report

    def _fetch(self, a, release, asset):
        """Download one asset into the app's cache folder and verify it when the release publishes a checksum."""
        folder = os.path.join(self.runtime_dir, a["id"], "downloads")
        shutil.rmtree(folder, ignore_errors=True)
        path = os.path.join(folder, asset["name"])
        got = install.download(asset["url"], path, self._progress(a, "Downloading"), self.cancel, asset.get("size", 0))
        want = asset.get("sha256") or ""
        if not want:
            for src in assets.checksum_sources(release["assets"], asset["name"]):
                try:
                    want = assets.find_sha256(sources.fetch_text(src["url"]), asset["name"]) or ""
                except sources.SourceError:
                    continue
                if want:
                    break
        if want and want != got:
            install._rm(path)
            raise InstallError("Checksum mismatch: the download was discarded")
        return path, got, bool(want)

    def install(self, app_id, tag=None, confirmed=False):
        """Install or update. Returns a dict telling the UI what happened or what it must do next:
             {"done": True, ...}                          installed
             {"confirm": {...}}                           archive: show the install command and script first
             {"decky": {url, name, version, sha256}}      Decky plugin: the UI installs it through Decky
        """
        if not self.job_lock.acquire(blocking=False):
            raise InstallError("Another install is running")
        a = self.get(app_id)
        try:
            self.cancel.clear()
            if a["kind"] == REMOTE:
                return self._install_flatpak(a, tag)
            release, asset = self._release(a, tag)
            tag = release["tag"]
            key = (app_id, tag)
            if a["kind"] == "archive" and key in self.prepared and confirmed:
                return self._run_archive(a, tag, **self.prepared.pop(key))
            path, sha, verified = self._fetch(a, release, asset)
            a["verified"] = verified
            kind = a["kind"]
            if kind == "decky":
                info = install.decky_plugin_info(path)
                if not info:
                    raise InstallError("This download is not a Decky plugin")
                with self.lock:
                    a["deckyName"] = info[0]
                    self.save()
                # Decky installs from the verified local copy (it checks the hash again) and shows its own prompt
                return {"decky": {"artifact": "file://" + path, "name": info[0], "version": info[1] or tag.lstrip("v"),
                                  "sha256": sha, "tag": tag, "installed": bool(a.get("installed"))}}
            if kind == "archive":
                dest = install.extract(path, os.path.join(self.runtime_dir, a["id"], "releases", re.sub(r"[^\w.-]", "_", tag)))
                install._rm(path)
                root = install.content_root(dest)
                argv = install.find_command(root, a.get("command", ""))
                if not confirmed:
                    script, text = install.preview(argv, root)
                    self.prepared[key] = {"root": root, "argv": argv}
                    return {"confirm": {"tag": tag, "command": " ".join(os.path.relpath(x, root) if x.startswith(root) else x
                                                                        for x in argv),
                                        "script": script, "preview": text, "verified": verified}}
                return self._run_archive(a, tag, root, argv)
            if kind == "flatpak":
                self.status[app_id] = "Installing"
                before = install.flatpak_apps(self.home)
                install.install_flatpak(path, self.home, asset["name"])
                changed = [k for k, v in install.flatpak_apps(self.home).items() if before.get(k) != v]
                if len(changed) == 1:                     # the app this bundle holds (a Steam entry runs it by id)
                    a["flatpakRef"] = changed[0]
                install._rm(path)
            else:                                         # appimage, binary, apk, file
                target = install.expand(a["target"] or self.default_target(kind, a["name"], asset["name"]), self.home)
                if kind == "apk":
                    install.check_apk(path, target, self.home)
                install.replace_file(path, target, executable=kind in ("appimage", "binary"))
                a["target"] = target
            return self._installed(a, tag, verified)
        finally:
            self.status.pop(app_id, None)
            self.job_lock.release()

    def _run_archive(self, a, tag, root, argv):
        self.status[a["id"]] = "Running install script"
        self.emit("progress", a["id"], self.status[a["id"]])
        log = os.path.join(self.log_dir, f"{a['id']}.log")
        install.run_command(argv, root, self.home, log, self.cancel)
        result = self._installed(a, tag, a.get("verified"))
        self._prune_releases(a)
        return result

    def _prune_releases(self, a):
        """Keep the installed release and the one before it (for rollback)."""
        base = os.path.join(self.runtime_dir, a["id"], "releases")
        keep = {re.sub(r"[^\w.-]", "_", t) for t in (a.get("installed"), a.get("previous")) if t}
        for d in os.listdir(base) if os.path.isdir(base) else []:
            if d not in keep:
                shutil.rmtree(os.path.join(base, d), ignore_errors=True)

    def _installed(self, a, tag, verified, previous=None):
        with self.lock:
            previous = a.get("installed") if previous is None else previous
            if previous and previous != tag:
                a["previous"] = previous
            a["installed"], a["installedBy"], a["verified"], a["error"] = tag, "decktainium", verified, ""
            if a.get("skip") == tag:
                a["skip"] = ""
            self.save()
        self.emit("installed", a["id"], a["name"], tag)
        return {"done": True, "tag": tag, "verified": verified}

    # ------------------------------------------------------------------ Steam library entries
    def shortcut_plan(self, app_id):
        """What the UI needs to keep this project's Steam entry right:
             spec      what the entry should launch (None while nothing is installed)
             present   the recorded entry still exists in Steam
             existing  an entry the user already has that launches the same thing (reused, never duplicated)
             changes   {field: value} to set on the entry Decktainium made: after an update moved or renamed what
                       it launches, or the project was renamed (an entry the user made is never changed)"""
        with self.lock:
            a = dict(self.get(app_id))
        spec = shortcuts.launch_spec(a)
        appid = a.get("steamAppId") or 0
        current = shortcuts.entry(appid, self.home)
        present = current is not None
        existing = 0 if present or not spec else shortcuts.find_existing(spec, self.home)
        changes = shortcuts.changes(spec, a.get("steamSpec"), current) if a.get("steamOwned") and appid else {}
        return {"spec": spec, "present": present, "existing": existing, "changes": changes, "stale": bool(changes)}

    def set_shortcut(self, app_id, appid, owned=False, applied=None):
        """Record the Steam entry (appid 0: none). Owned entries were made by Decktainium and are removed with it;
        `applied` is the launch spec Decktainium set on it, so the next change sets only what differs."""
        with self.lock:
            a = self.get(app_id)
            a["steamAppId"], a["steamOwned"] = int(appid or 0), bool(owned and appid)
            if not a["steamOwned"]:
                a.pop("steamSpec", None)
            elif applied:
                a["steamSpec"] = {k: applied.get(k, "") for k in shortcuts.FIELDS}
            self.save()
            return self.view(a)

    def decky_installed(self, app_id, tag):
        """The UI reports that Decky finished installing a plugin release."""
        a = self.get(app_id)
        return self._installed(a, tag, a.get("verified"))

    def rollback(self, app_id):
        if not self.job_lock.acquire(blocking=False):
            raise InstallError("Another install is running")
        try:
            a = self.get(app_id)
            prev = a.get("previous")
            if not prev:
                raise InstallError("No previous version to go back to")
            if a["kind"] == REMOTE:
                self._rollback_flatpak(a)
                return self.view(a)
            if a["kind"] == "archive":
                root = os.path.join(self.runtime_dir, a["id"], "releases", re.sub(r"[^\w.-]", "_", prev))
                if not os.path.isdir(root):
                    raise InstallError("The previous release is no longer kept")
                root = install.content_root(root)
                install.run_command(install.find_command(root, a.get("command", "")), root, self.home,
                                    os.path.join(self.log_dir, f"{a['id']}.log"), self.cancel)
            elif a["kind"] in ("appimage", "binary", "apk", "file"):
                install.rollback_file(a["target"])
            else:
                raise InstallError("Rollback is not available for this kind of app")
            with self.lock:
                a["previous"], a["installed"] = a["installed"], prev
                a["skip"] = a["previous"]          # don't offer the version we just left straight back
                self.save()
            return self.view(a)
        finally:
            self.job_lock.release()

    def log(self, app_id):
        try:
            with open(os.path.join(self.log_dir, f"{app_id}.log"), errors="replace") as f:
                return f.read()[-20000:]
        except OSError:
            return ""

    def announce(self):
        """Updates not announced yet: each new version is announced once, not at every check while it waits."""
        with self.lock:
            fresh = []
            for a in self.apps:
                if self.view(a)["update"] and a.get("notified") != a["latest"]:
                    a["notified"] = a["latest"]
                    fresh.append({"id": a["id"], "name": a["name"], "installed": a.get("installed") or "", "latest": a["latest"]})
            if fresh:
                self.save()
            return fresh

    def auto_candidates(self):
        """Apps set to update automatically that have an update waiting."""
        with self.lock:
            return [a["id"] for a in self.apps if a.get("policy") == "auto" and self.view(a)["update"]]
