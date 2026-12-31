"""Steam library entries for installed projects.

Steam's own API (in the UI) creates and removes the entries; this module says what an entry should launch and
reads Steam's shortcuts.vdf to find entries that already exist, so a project the user added to Steam by hand is
reused instead of duplicated. Launches follow the ArmadaOS convention the Armada Store uses: the file itself is
the target, run through armada-game-launch, and Android apps through the lepton_armada compatibility tool.
"""
import glob, os, re, struct

LAUNCH_WRAPPER = "/usr/libexec/armada/armada-game-launch"
DEFAULT_LAUNCH_OPTIONS = f"{LAUNCH_WRAPPER} %command%"
ANDROID_COMPAT_TOOL = "lepton_armada"
ANDROID_COMPAT_TOOL_DIR = "/usr/share/steam/compatibilitytools.d/lepton-armada"
FLATPAK = "/usr/bin/flatpak"
KINDS = ("appimage", "binary", "apk", "flatpak", "flatpak-remote")   # the kinds that install something Steam can start


def options(extra=""):
    """Launch options with the ArmadaOS wrapper in front (it applies per-game settings), when this system has it."""
    if not os.path.exists(LAUNCH_WRAPPER):
        return extra
    return " ".join(filter(None, (DEFAULT_LAUNCH_OPTIONS, extra)))


def supported(a):
    """Why a project cannot have a Steam entry, or "" when it can."""
    if a["kind"] not in KINDS:
        return "Only apps Decktainium installs as a program can be added to Steam"
    if a["kind"] == "apk" and not os.path.isdir(ANDROID_COMPAT_TOOL_DIR):
        return "Android apps cannot run from Steam on this system"
    return ""


def launch_spec(a):
    """What the entry runs: {name, exe, startDir, launchOptions[, compatTool]}, or None while nothing is installed."""
    if supported(a) or not a.get("installed"):
        return None
    if a["kind"] in ("flatpak", "flatpak-remote"):
        ref = a.get("flatpakRef")
        if not ref:
            return None
        return {"name": a["name"], "exe": FLATPAK, "startDir": os.path.expanduser("~"),
                "launchOptions": options(f"run {ref}")}
    target = a.get("target") or ""
    if not target or not os.path.isfile(target):
        return None
    spec = {"name": a["name"], "exe": target, "startDir": os.path.dirname(target), "launchOptions": options()}
    if a["kind"] == "apk":
        spec["compatTool"] = ANDROID_COMPAT_TOOL
    return spec


# ------------------------------------------------------------------ reading shortcuts.vdf (binary KeyValues)
def _parse(data, i=0):
    out = {}
    while i < len(data):
        t = data[i]
        i += 1
        if t == 0x08:                                    # end of this map
            return out, i
        end = data.index(b"\0", i)
        key = data[i:end].decode("utf-8", "replace").lower()
        i = end + 1
        if t == 0x00:
            out[key], i = _parse(data, i)
        elif t == 0x01:
            end = data.index(b"\0", i)
            out[key] = data[i:end].decode("utf-8", "replace")
            i = end + 1
        elif t == 0x02:
            out[key] = struct.unpack_from("<I", data, i)[0]   # unsigned: the appid the Steam UI uses
            i += 4
        elif t == 0x07:
            out[key] = struct.unpack_from("<Q", data, i)[0]
            i += 8
        else:
            raise ValueError(f"unknown field type {t}")
    return out, i


def steam_shortcuts(home):
    """Every non-Steam shortcut of every Steam user on this device."""
    found = []
    for path in glob.glob(os.path.join(home, ".local/share/Steam/userdata/*/config/shortcuts.vdf")):
        try:
            with open(path, "rb") as f:
                root, _ = _parse(f.read())
        except (OSError, ValueError, IndexError, struct.error):
            continue
        found.extend(v for v in (root.get("shortcuts") or {}).values() if isinstance(v, dict))
    return found


def _same_exe(a, b):
    a, b = a.strip().strip('"'), b.strip().strip('"')
    return bool(a) and (a == b or os.path.realpath(a) == os.path.realpath(b))


def find_existing(spec, home):
    """The appid of an entry that already launches this, or 0."""
    for s in steam_shortcuts(home):
        if not _same_exe(s.get("exe", ""), spec["exe"]):
            continue
        if spec["exe"] == FLATPAK and spec["launchOptions"].split(" run ", 1)[-1] not in s.get("launchoptions", ""):
            continue                                     # another flatpak's entry
        return s.get("appid") or 0
    return 0


def entry(appid, home):
    """The Steam entry with this appid, as shortcuts.vdf has it, or None."""
    return next((s for s in steam_shortcuts(home) if appid and s.get("appid") == appid), None)


def exists(appid, home):
    return entry(appid, home) is not None


FIELDS = ("name", "exe", "startDir", "launchOptions")


def changes(spec, applied, current):
    """What to set on an entry Decktainium made so it launches `spec` again: {field: value}, empty when nothing.

    `applied` is the spec it last set on the entry. Only fields Decktainium itself changed since then are set, so
    a name or launch option the user edited in Steam stays theirs. Entries made before Decktainium recorded that
    (`applied` empty) are compared with what Steam has (`current`, from shortcuts.vdf): the program and its folder,
    and for a Flatpak the app it runs."""
    if not spec:
        return {}
    if applied:
        return {k: spec[k] for k in FIELDS if spec.get(k) != applied.get(k)}
    if not current:
        return {}
    out = {}
    if not _same_exe(current.get("exe", ""), spec["exe"]):
        out["exe"], out["startDir"] = spec["exe"], spec["startDir"]
    if spec["exe"] == FLATPAK and spec["launchOptions"].split(" run ", 1)[-1] not in current.get("launchoptions", ""):
        out["launchOptions"] = spec["launchOptions"]
    return out


def guess_flatpak(a, installed):
    """The app id of an adopted Flatpak, from the installed app ids: the one whose last part is the project's name."""
    names = {re.sub(r"[^a-z0-9]", "", (a.get(k) or "").lower()) for k in ("name", "repo")} - {""}
    hits = [ref for ref in installed if re.sub(r"[^a-z0-9]", "", ref.rsplit(".", 1)[-1].lower()) in names]
    return hits[0] if len(hits) == 1 else ""
