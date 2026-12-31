"""Which file of a release to install, what kind of thing it is, and how to verify it."""
import platform, re

KINDS = ("appimage", "decky", "apk", "flatpak", "archive", "binary", "file")
KIND_LABELS = {
    "appimage": "AppImage",
    "decky": "Decky plugin",
    "apk": "Android app (Lepton)",
    "flatpak": "Flatpak bundle",
    "archive": "Archive + install script",
    "binary": "Program (~/.local/bin)",
    "file": "Download only",
    "flatpak-remote": "Flatpak app",          # installed from a Flatpak remote, not from a release file (see flatpaks.py)
}
# never installable here: other systems, signatures, checksums, source code
SKIP = re.compile(r"\.(exe|msi|msix|dmg|pkg|deb|rpm|snap|ipa|appx|sig|asc|minisig|pem|sha\d*|sha\d+sum|md5|b3|txt|json|yml|"
                  r"yaml|sbom|spdx|intoto|jsonl)$|^(sha\d*sums?|checksums?)([._-].*)?$|source[._-]?code", re.I)
ARCHIVE = re.compile(r"\.(zip|tar\.gz|tgz|tar\.xz|txz|tar\.bz2|tbz2|tar\.zst|tar)$", re.I)
FOREIGN = re.compile(r"(x86[_-]?64|amd64|\bx64\b|i[3-6]86|\bx86\b|armv7|armhf|armeabi(?!-v8a)|\bwin(dows|32|64)?\b|"
                     r"mac(os)?\b|darwin|osx|apple|\bios\b|freebsd|\.exe)", re.I)
NATIVE = re.compile(r"(aarch64|arm64|armv8|arm64-v8a)", re.I)


def machine():
    m = platform.machine().lower()
    return "aarch64" if m in ("aarch64", "arm64") else m


def guess_kind(name):
    n = name.lower()
    if SKIP.search(n):
        return None
    if n.endswith(".appimage"):
        return "appimage"
    if n.endswith(".apk"):
        return "apk"
    if n.endswith((".flatpak", ".flatpakref")):
        return "flatpak"
    if ARCHIVE.search(n):
        return "decky" if "decky" in n and n.endswith(".zip") else "archive"
    # no file extension (dots inside a version number do not count): a program
    if not re.search(r"\.[a-z][a-z0-9]{0,4}$", n) or n.endswith((".bin", ".run")):
        return "binary"
    return "file"


def score(name, arch=None):
    """Higher is a better match for this device; None means not installable here."""
    arch = arch or machine()
    kind = guess_kind(name)
    if kind is None:
        return None
    s = 0
    native = bool(NATIVE.search(name))
    foreign = bool(FOREIGN.search(name))
    if arch == "aarch64":
        if native:
            s += 20
        elif foreign:
            return None if kind != "apk" or "x86" in name.lower() else s - 5
    else:
        if native:
            return None
        if re.search(r"x86[_-]?64|amd64|\bx64\b", name, re.I):
            s += 20
    if re.search(r"linux", name, re.I):
        s += 3
    if re.search(r"universal|noarch|any", name, re.I):
        s += 2
    if re.search(r"debug|symbols|dbg", name, re.I):
        s -= 15
    s += {"appimage": 6, "decky": 6, "apk": 5, "flatpak": 4, "archive": 3, "binary": 2, "file": 0}[kind]
    return s


def candidates(assets, arch=None):
    """Installable assets, best first, each with its kind and score."""
    out = []
    for a in assets:
        sc = score(a["name"], arch)
        if sc is not None:
            out.append(dict(a, kind=guess_kind(a["name"]), score=sc))
    return sorted(out, key=lambda a: -a["score"])


def pick(assets, pattern=None, kind=None, arch=None):
    """The asset to install: a saved name pattern wins, then the best one of the saved kind, then the best overall."""
    cands = candidates(assets, arch)
    if pattern:
        rx = re.compile(pattern, re.I)
        matching = [a for a in assets if rx.search(a["name"])]
        if matching:
            best = next((c for c in cands if c["name"] == matching[0]["name"]), None)
            return best or dict(matching[0], kind=kind or guess_kind(matching[0]["name"]) or "file", score=0)
        return None
    if kind:
        same = [c for c in cands if c["kind"] == kind or (kind == "decky" and c["kind"] == "archive")]
        if same:
            return same[0]
    return cands[0] if cands else None


def pattern_for(name, tag):
    """A name pattern that keeps matching in later releases: the version in the name becomes a wildcard."""
    esc = re.escape(name)
    v = tag.lstrip("vV")                    # "Ludo-v1.0.0-beta.39-decky.zip": keep the "v", generalise the rest
    if v and v[0].isdigit():
        esc = esc.replace(re.escape(v), r"[0-9][0-9A-Za-z._+-]*")
    esc = re.sub(r"(\\\.)?\d+(\\\.\d+)+", r"[0-9][0-9A-Za-z._+-]*", esc)   # other dotted versions in the name
    return "^" + esc + "$"


CHECKSUM_NAME = re.compile(r"(sha256|checksum|sums)", re.I)


def checksum_sources(assets, name):
    """Assets that may hold the SHA-256 of `name`, most specific first."""
    exact = [a for a in assets if a["name"].lower() in (f"{name}.sha256".lower(), f"{name}.sha256sum".lower())]
    lists = [a for a in assets if a not in exact and CHECKSUM_NAME.search(a["name"]) and a["name"] != name
             and a["size"] < (1 << 20) and not re.search(r"\.(sig|asc|minisig)$", a["name"], re.I)
             and not re.search(r"sha(1|512|384)|md5", a["name"], re.I)]
    return exact + lists


def find_sha256(text, name):
    """The hash for `name` in a checksum file: 'hash  name', 'hash *name', 'SHA256 (name) = hash', or a bare hash."""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    for l in lines:
        m = re.fullmatch(r"([0-9a-fA-F]{64})\s+\*?(?:\./)?(.+)", l)
        if m and m.group(2).strip().rsplit("/", 1)[-1] == name:
            return m.group(1).lower()
        m = re.fullmatch(r"SHA256\s*\((.+)\)\s*=\s*([0-9a-fA-F]{64})", l)
        if m and m.group(1).rsplit("/", 1)[-1] == name:
            return m.group(2).lower()
    if len(lines) == 1 and re.fullmatch(r"[0-9a-fA-F]{64}", lines[0].split()[0]) and len(lines[0].split()) <= 2:
        only = lines[0].split()
        if len(only) == 1 or only[1].lstrip("*").rsplit("/", 1)[-1] == name:
            return only[0].lower()
    return None
