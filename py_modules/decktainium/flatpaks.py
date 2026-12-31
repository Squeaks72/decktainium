"""Flatpak apps installed from a remote (Flathub or any other), in the user's or the system's installation.

Everything goes through the `flatpak` command, run as the desktop user with C-locale output so it can be parsed:
  installed(home)                 the apps of both installations, for the picker
  find(home, app_id)              one installed app, or None
  remotes(home)                   the configured remotes
  remote_info(home, ...)          what a remote has for a ref now (version, commit)
  update / install                change the installed app; a system installation may need an administrator

Flatpak reports commits in two lengths (12 characters in `flatpak list`, all 64 in `remote-info`), so commits are
compared by their common start.
"""
import re, subprocess

from .install import InstallError, clean_env
from .sources import SourceError

INSTALLATIONS = ("user", "system")
TIMEOUT = 60
UPDATE_TIMEOUT = 30 * 60
APP_ID = re.compile(r"[A-Za-z_][\w-]*(\.[A-Za-z0-9_][\w-]*){2,}")
LIST_COLUMNS = ("application", "name", "version", "branch", "arch", "origin", "active")
# what flatpak says when the system helper refuses a user without an administrator's consent
DENIED = re.compile(r"not allowed|authori[sz]|authenticat|polkit|permission denied|access denied|system[- ]helper|"
                    r"interactive authentication", re.I)


def valid_id(app_id):
    return bool(APP_ID.fullmatch(app_id or ""))


def _env(home):
    return dict(clean_env(home), LC_ALL="C", LANG="C")


def _run(home, args, timeout=TIMEOUT):
    """(returncode, stdout, stderr) of `flatpak <args>`; returncode -1 when flatpak cannot be run at all."""
    try:
        r = subprocess.run(["flatpak", *args], env=_env(home), capture_output=True, text=True, timeout=timeout,
                           stdin=subprocess.DEVNULL)
    except FileNotFoundError:
        return -1, "", "flatpak is not installed on this system"
    except (OSError, subprocess.SubprocessError) as e:
        return -1, "", f"flatpak did not answer: {e}"
    return r.returncode, r.stdout, r.stderr


def _last_line(text, default):
    lines = [l.strip() for l in (text or "").splitlines() if l.strip()]
    return re.sub(r"^error:\s*", "", lines[-1], flags=re.I) if lines else default


def same_commit(a, b):
    a, b = (a or "").strip().lower(), (b or "").strip().lower()
    return bool(a and b) and (a.startswith(b) or b.startswith(a))


def label(version, commit):
    """How a build is shown and stored as a version: its version, or the start of its commit."""
    return (version or "").strip() or (commit or "")[:12]


def ref(app):
    return f"app/{app['id']}/{app['arch']}/{app['branch']}" if app.get("arch") and app.get("branch") else app["id"]


def installed(home):
    """Every installed app, user installation first: [{id, name, version, branch, arch, origin, commit, installation}]."""
    out = []
    for inst in INSTALLATIONS:
        code, stdout, _ = _run(home, ["list", "--app", f"--{inst}", "--columns=" + ",".join(LIST_COLUMNS)])
        if code != 0:
            continue
        for line in stdout.splitlines():
            cols = line.split("\t")
            if len(cols) < len(LIST_COLUMNS) or not valid_id(cols[0].strip()):
                continue
            app_id, name, version, branch, arch, origin, active = (c.strip() for c in cols[:len(LIST_COLUMNS)])
            out.append({"id": app_id, "name": name or app_id.rsplit(".", 1)[-1], "version": version, "branch": branch,
                        "arch": arch, "origin": origin, "commit": active, "installation": inst})
    return out


def find(home, app_id, installation=""):
    """The installed app with this id (in that installation, when given; else the user's copy first), or None."""
    for app in installed(home):
        if app["id"] == app_id and (not installation or app["installation"] == installation):
            return app
    return None


def full_commit(home, installation, app_ref):
    """The whole commit of an installed app (`flatpak list` shows only its start; --commit needs all of it)."""
    code, stdout, _ = _run(home, ["info", f"--{installation}", "--show-commit", app_ref])
    commit = stdout.strip() if code == 0 else ""
    return commit if re.fullmatch(r"[0-9a-f]{64}", commit) else ""


def remotes(home):
    """[{name, installation, verified}] of the configured, enabled remotes."""
    out = []
    for inst in INSTALLATIONS:
        code, stdout, _ = _run(home, ["remotes", f"--{inst}", "--columns=name,options"])
        if code != 0:
            continue
        for line in stdout.splitlines():
            name, _, options = (line + "\t").partition("\t")
            opts = {o.strip() for o in options.split(",")}
            if name.strip() and "disabled" not in opts:
                out.append({"name": name.strip(), "installation": inst, "verified": "no-gpg-verify" not in opts})
    return out


def _fields(text):
    """The 'Key: value' lines of `flatpak info` / `remote-info`, keys lower-case, plus the title line's name."""
    fields, lines = {}, text.splitlines()
    for line in lines:
        m = re.match(r"^\s*([A-Za-z][A-Za-z ]*?):\s?(.*)$", line)
        if m and m.group(1).lower() not in fields:
            fields[m.group(1).lower()] = m.group(2).strip()
    title = next((l.strip() for l in lines if l.strip()), "")
    if title and ":" not in title:
        fields["title"] = title.split(" - ", 1)[0].strip()
    return fields


def remote_info(home, installation, remote, ref_or_id):
    """What `remote` offers now for an app: {version, commit, ref, name}. Raises SourceError when it cannot say."""
    code, stdout, stderr = _run(home, ["remote-info", f"--{installation}", remote, ref_or_id])
    if code != 0:
        raise SourceError(f"Flatpak remote {remote}: {_last_line(stderr, 'no answer')}")
    f = _fields(stdout)
    if not f.get("commit"):
        raise SourceError(f"Flatpak remote {remote} did not say which build it has")
    return {"version": f.get("version", ""), "commit": f["commit"], "ref": f.get("ref", ""), "name": f.get("title", "")}


def locate(home, app_id):
    """The remotes that have an app that is not installed yet: [{remote, installation, verified, version, commit, ref,
    name}], the user's remotes first."""
    found = []
    for r in remotes(home):
        try:
            info = remote_info(home, r["installation"], r["name"], app_id)
        except SourceError:
            continue
        found.append({"remote": r["name"], "installation": r["installation"], "verified": r["verified"], **info})
    return found


def _change(home, args, installation, app_id, what):
    code, stdout, stderr = _run(home, args, timeout=UPDATE_TIMEOUT)
    if code == 0:
        return stdout[-4000:]
    if installation == "system" and DENIED.search(stderr or ""):
        raise InstallError(f"{app_id} is installed for all users, and flatpak needs an administrator to {what} it. "
                           f"In Desktop Mode, use Discover or run: sudo flatpak {args[0]} {app_id}")
    raise InstallError("flatpak: " + _last_line(stderr, f"{what} failed"))


def update(home, installation, app_ref, app_id, commit=""):
    """Update to the newest build, or move to `commit` (a rollback)."""
    args = ["update", f"--{installation}", "--noninteractive", "-y"] + ([f"--commit={commit}"] if commit else [])
    return _change(home, args + [app_ref], installation, app_id, "update")


def install_app(home, installation, remote, app_ref, app_id):
    return _change(home, ["install", f"--{installation}", "--noninteractive", "-y", remote, app_ref], installation,
                   app_id, "install")
