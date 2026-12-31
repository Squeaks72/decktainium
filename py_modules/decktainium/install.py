"""Downloading, verifying and installing one release asset, per kind. Everything runs as the desktop user.

Each installer keeps the previous version next to the new one, so it can be rolled back:
  appimage / binary / apk / file   the replaced file is kept as <file>.previous
  archive                          the previous extracted release stays in the cache with its install command
  flatpak, decky                   no rollback (flatpak and Decky manage those themselves)
"""
import hashlib, json, os, re, shlex, shutil, signal, stat, subprocess, tarfile, time, urllib.request, zipfile

from .sources import USER_AGENT, urlopen

CHUNK = 1 << 16
SCRIPT_TIMEOUT = 20 * 60
SCRIPT_CANDIDATES = ("install.sh", "Install-on-Thor.sh", "install", "setup.sh", "Install-Linux.sh")


class InstallError(Exception):
    pass


class Cancelled(InstallError):
    pass


def clean_env(home):
    """The environment for programs we start: Decky's own bundled libraries must not leak into them."""
    uid = os.getuid()
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("LD_", "PYTHON", "_MEI", "QT_", "SSL_CERT")) and k not in ("PYINSTALLER_RESET_ENVIRONMENT",)}
    run = f"/run/user/{uid}"
    env.update(HOME=home, PATH=f"{home}/.local/bin:/usr/local/bin:/usr/bin:/bin", LANG=env.get("LANG", "C.UTF-8"))
    if os.path.isdir(run):
        env.setdefault("XDG_RUNTIME_DIR", run)
        env.setdefault("DBUS_SESSION_BUS_ADDRESS", f"unix:path={run}/bus")
    return env


def download(url, dest, progress=None, cancel=None, expected_size=0):
    """Stream url to dest (via dest.part) and return its SHA-256."""
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    part = dest + ".part"
    h = hashlib.sha256()
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urlopen(req, 60) as r, open(part, "wb") as f:
            total = int(r.headers.get("Content-Length") or expected_size or 0)
            done, last = 0, 0.0
            while True:
                if cancel and cancel.is_set():
                    raise Cancelled("Cancelled")
                chunk = r.read(CHUNK)
                if not chunk:
                    break
                f.write(chunk)
                h.update(chunk)
                done += len(chunk)
                if progress and time.monotonic() - last > 0.25:
                    last = time.monotonic()
                    progress(done, total)
        if progress:
            progress(done, total or done)
        os.replace(part, dest)
    except Cancelled:
        _rm(part)
        raise
    except (OSError, ValueError) as e:
        _rm(part)
        raise InstallError(f"Download failed: {getattr(e, 'reason', e)}") from None
    return h.hexdigest()


def _rm(path):
    try:
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path)
        else:
            os.remove(path)
    except FileNotFoundError:
        pass


def expand(path, home):
    path = os.path.expanduser(path.replace("~", home, 1) if path.startswith("~") else path)
    if not os.path.isabs(path):
        raise InstallError(f"Install location must be an absolute path: {path}")
    return os.path.normpath(path)


def replace_file(new, target, executable):
    """Move a downloaded file into place, keeping the old one as <target>.previous."""
    os.makedirs(os.path.dirname(target), exist_ok=True)
    if executable:
        os.chmod(new, os.stat(new).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    previous = target + ".previous"
    if os.path.lexists(target):
        _rm(previous)
        shutil.copy2(target, previous) if os.path.islink(target) else os.replace(target, previous)
    shutil.move(new, target)
    return previous if os.path.exists(previous) else None


APK_INFO = ".local/share/Steam/steamapps/common/Lepton/liblepton/apk_extractor/bin/apk-info-extractor"


def apk_info(path, home):
    """(app id, version code) of an APK, read with Lepton's own tool; None when Lepton is not installed."""
    tool = os.path.join(home, APK_INFO)
    if not os.access(tool, os.X_OK):
        return None
    out = []
    for flag in ("--print-app-id", "--print-app-version"):
        try:
            r = subprocess.run([tool, flag, path], capture_output=True, text=True, timeout=60, env=clean_env(home))
        except (OSError, subprocess.TimeoutExpired):
            return None
        out.append(r.stdout.strip() if r.returncode == 0 else "")
    return out[0], int(out[1]) if out[1].isdigit() else -1


def check_apk(new, target, home):
    """Refuse an APK that is not an Android app, is a different app than the one it replaces, or is older."""
    info = apk_info(new, home)
    if info is None:
        return
    app_id, code = info
    if not app_id or code < 0:
        raise InstallError("The download is not a valid Android app")
    old = apk_info(target, home) if os.path.isfile(target) else None
    if old and old[0] and old[0] != app_id:
        raise InstallError(f"The download is {app_id}, but {os.path.basename(target)} is {old[0]}: nothing was replaced")
    if old and old[1] > code:
        raise InstallError(f"The download is older than the installed app (version {code} < {old[1]}): nothing was replaced")


def rollback_file(target):
    previous = target + ".previous"
    if not os.path.exists(previous):
        raise InstallError("No previous version is kept for this app")
    swap = target + ".swap"
    os.replace(target, swap) if os.path.exists(target) else None
    os.replace(previous, target)
    if os.path.exists(swap):
        os.replace(swap, previous)


def flatpak_apps(home, scope="--user"):
    """{app id: active commit} of the user's flatpak apps (scope "" adds the system's), to tell which one a bundle
    installed."""
    try:
        r = subprocess.run(["flatpak", "list", "--app", *filter(None, [scope]), "--columns=application,active"], env=clean_env(home),
                           capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return {}
    return dict(line.split("\t", 1) for line in r.stdout.splitlines() if "\t" in line)


def install_flatpak(path, home, url_name):
    cmd = ["flatpak", "install", "--user", "--noninteractive", "-y"]
    cmd += ["--from", path] if url_name.lower().endswith(".flatpakref") else ["--bundle", path]
    r = subprocess.run(cmd, env=clean_env(home), capture_output=True, text=True, timeout=SCRIPT_TIMEOUT)
    if r.returncode != 0:
        raise InstallError("flatpak: " + (r.stderr.strip().splitlines() or ["install failed"])[-1])
    return r.stdout[-4000:]


def extract(archive, dest):
    """Unpack safely: no absolute paths, no escaping the folder, no device files."""
    _rm(dest)
    os.makedirs(dest)
    root = os.path.realpath(dest)
    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as z:
            for info in z.infolist():
                target = os.path.realpath(os.path.join(dest, info.filename))
                if not (target == root or target.startswith(root + os.sep)):
                    raise InstallError(f"Unsafe path in archive: {info.filename}")
                z.extract(info, dest)
                mode = (info.external_attr >> 16) & 0o777
                if mode and not info.is_dir():
                    os.chmod(target, mode)
    else:
        try:
            with tarfile.open(archive) as t:
                t.extractall(dest, filter="data")
        except (tarfile.TarError, OSError) as e:
            raise InstallError(f"Could not unpack the archive: {e}") from None
    return dest


def content_root(dest):
    """Archives usually hold one top-level folder: that is where install scripts live."""
    entries = [e for e in os.listdir(dest) if not e.startswith(".")]
    if len(entries) == 1 and os.path.isdir(os.path.join(dest, entries[0])):
        return os.path.join(dest, entries[0])
    return dest


def find_command(root, configured=""):
    """The install command (argv) inside an unpacked release, relative paths resolved against its folder."""
    if configured.strip():
        argv = shlex.split(configured)
        first, inside = argv[0], os.path.join(root, argv[0])
        if not os.path.isabs(first) and ("/" in first or os.path.exists(inside)):   # a file of the release
            first = os.path.normpath(inside)
            if not os.path.realpath(first).startswith(os.path.realpath(root) + os.sep):
                raise InstallError("The install command must point inside the release")
        return [first] + argv[1:]
    for name in SCRIPT_CANDIDATES:
        p = os.path.join(root, name)
        if os.path.isfile(p):
            return [p]
    raise InstallError("No install script found in the release; set the install command in the app's options")


def preview(argv, root, limit=400):
    """The script a command would run, for the user to read first."""
    for a in argv:
        p = a if os.path.isabs(a) else os.path.join(root, a)
        if os.path.isfile(p) and os.path.getsize(p) < (4 << 20):
            try:
                with open(p, encoding="utf-8", errors="replace") as f:
                    lines = f.read().splitlines()
                more = f"\n… {len(lines) - limit} more lines" if len(lines) > limit else ""
                return os.path.relpath(p, root), "\n".join(lines[:limit]) + more
            except OSError:
                pass
    return "", ""


def run_command(argv, root, home, log_path, cancel=None):
    """Run an install command as the user, logging its output; raise if it fails."""
    if os.path.isfile(argv[0]) and (argv[0].endswith(".sh") or not os.access(argv[0], os.X_OK)):
        argv = ["bash", *argv]
    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    with open(log_path, "w") as log:
        log.write(f"$ {shlex.join(argv)}\n(in {root})\n\n")
        log.flush()
        p = subprocess.Popen(argv, cwd=root, env=clean_env(home), stdout=log, stderr=subprocess.STDOUT,
                             stdin=subprocess.DEVNULL, start_new_session=True)
        deadline = time.monotonic() + SCRIPT_TIMEOUT
        while p.poll() is None:
            if (cancel and cancel.is_set()) or time.monotonic() > deadline:
                os.killpg(p.pid, signal.SIGTERM)
                p.wait(10)
                raise InstallError("Install script stopped (cancelled or took over 20 minutes)")
            time.sleep(0.2)
    if p.returncode != 0:
        tail = ""
        try:
            with open(log_path, errors="replace") as f:
                tail = [l for l in f.read().splitlines() if l.strip()][-1]
        except (OSError, IndexError):
            pass
        raise InstallError(f"Install script failed (exit {p.returncode}){': ' + tail if tail else ''}")


def decky_plugin_info(zip_path):
    """(plugin name, version) from a Decky plugin zip, or None if it is not one."""
    try:
        with zipfile.ZipFile(zip_path) as z:
            names = z.namelist()
            pj = next((n for n in names if re.fullmatch(r"[^/]+/plugin\.json", n)), None)
            if not pj:
                return None
            meta = json.loads(z.read(pj))
            pkg = pj.rsplit("/", 1)[0] + "/package.json"
            version = json.loads(z.read(pkg)).get("version", "") if pkg in names else ""
            return meta.get("name") or "", version
    except (zipfile.BadZipFile, OSError, ValueError, KeyError):
        return None


def installed_decky_version(decky_home, plugin_name):
    """Version of an installed Decky plugin, found by its plugin.json name."""
    base = os.path.join(decky_home, "plugins")
    try:
        for d in os.listdir(base):
            try:
                with open(os.path.join(base, d, "plugin.json")) as f:
                    if json.load(f).get("name") != plugin_name:
                        continue
                with open(os.path.join(base, d, "package.json")) as f:
                    return json.load(f).get("version") or "?"
            except (OSError, ValueError):
                continue
    except OSError:
        pass
    return None
