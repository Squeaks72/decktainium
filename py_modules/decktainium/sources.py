"""Release lookups: GitHub, and Forgejo/Gitea hosts (Codeberg, self-hosted) through their GitHub-like API, plus links:
a release list in GitHub's JSON format hosted anywhere ("feed"), or a fixed download link that always serves the newest
build ("file").

Only public data is read. A GitHub token is optional (it raises the API limit from 60 to 5000 requests an hour); it is
passed in by the caller from the settings folder and is never logged or returned.
"""
import email.utils, functools, json, os, re, ssl, time, urllib.error, urllib.parse, urllib.request

USER_AGENT = "Decktainium (Decky plugin; +https://github.com/Squeaks72/decktainium)"
TIMEOUT = 20


class SourceError(Exception):
    pass


CA_BUNDLES = ("/etc/pki/tls/certs/ca-bundle.crt", "/etc/ssl/certs/ca-certificates.crt", "/etc/ssl/cert.pem",
              "/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem")


@functools.lru_cache(maxsize=1)
def ssl_context():
    """A verifying TLS context. Decky's bundled Python does not know where the system's CA certificates are, so its
    default context trusts nothing and every HTTPS request fails: load the system bundle explicitly."""
    ctx = ssl.create_default_context()
    if ctx.cert_store_stats().get("x509_ca", 0) == 0:
        for path in (os.environ.get("SSL_CERT_FILE", ""), *CA_BUNDLES):
            if path and os.path.isfile(path):
                ctx.load_verify_locations(cafile=path)
                break
    return ctx


def urlopen(req, timeout):
    return urllib.request.urlopen(req, timeout=timeout, context=ssl_context())


def parse_repo(url):
    """'https://github.com/o/r', 'github.com/o/r/releases', 'o/r' -> ('github.com', 'o', 'r')."""
    text = (url or "").strip()
    if not text:
        raise SourceError("Enter a repository link")
    if re.fullmatch(r"[\w.-]+/[\w.-]+", text):
        text = "https://github.com/" + text
    if "://" not in text:
        text = "https://" + text
    u = urllib.parse.urlparse(text)
    parts = [p for p in u.path.split("/") if p]
    if not u.hostname or len(parts) < 2:
        raise SourceError("Expected a link like https://github.com/owner/project")
    owner, repo = parts[0], parts[1]
    repo = repo[:-4] if repo.endswith(".git") else repo
    if not re.fullmatch(r"[\w.-]+", owner) or not re.fullmatch(r"[\w.-]+", repo):
        raise SourceError("That does not look like a repository link")
    return u.hostname.lower(), owner, repo


def repo_url(host, owner, repo):
    return f"https://{host}/{owner}/{repo}"


class RateLimited(SourceError):
    """GitHub's budget is (nearly) used up: nothing more is sent until `until` (epoch seconds)."""
    def __init__(self, until):
        self.until = until
        t = time.strftime("%H:%M", time.localtime(until))
        super().__init__(f"Paused to stay within GitHub's hourly limit, until {t}. A token in Settings raises the limit")


class Budget:
    """GitHub's request budget, learned from the X-RateLimit-* headers of every answer.

    RESERVE requests are kept back for installs, so routine checks stop before the limit is reached instead of running
    into it. After a refusal (403/429) nothing is sent until GitHub's reset time.
    """
    RESERVE = 6

    def __init__(self):
        self.limit = self.remaining = None
        self.reset = 0.0
        self.paused_until = 0.0

    def learn(self, headers):
        try:
            if headers.get("X-RateLimit-Limit"):
                self.limit = int(headers["X-RateLimit-Limit"])
                self.remaining = int(headers["X-RateLimit-Remaining"])
                self.reset = float(headers["X-RateLimit-Reset"])
        except (TypeError, ValueError):
            pass

    def refused(self, headers):
        self.learn(headers)
        retry = headers.get("Retry-After")
        until = time.time() + int(retry) if retry and retry.isdigit() else self.reset or time.time() + 3600
        self.paused_until = max(self.paused_until, until, time.time() + 60)

    def guard(self, routine):
        """Raise RateLimited instead of sending a request that would hit (or, for routine checks, approach) the limit."""
        now = time.time()
        if now < self.paused_until:
            raise RateLimited(self.paused_until)
        if self.remaining is not None and now < self.reset:
            floor = self.RESERVE if routine else 0
            if self.remaining <= floor:
                raise RateLimited(self.reset)

    def view(self):
        now = time.time()
        fresh = self.remaining is not None and now < self.reset
        return {"limit": self.limit, "remaining": self.remaining if fresh else self.limit,
                "reset": self.reset if fresh else 0, "pausedUntil": self.paused_until if now < self.paused_until else 0,
                "reserve": self.RESERVE}


GITHUB = Budget()


def _get(url, token=None, accept="application/json", cache=None, routine=False):
    """GET JSON. `cache` (a dict) enables conditional requests: an unchanged answer (304) reuses the stored copy, and
    with a token GitHub does not count it against the limit."""
    github = urllib.parse.urlparse(url).hostname == "api.github.com"
    if github:
        GITHUB.guard(routine)
    headers = {"User-Agent": USER_AGENT, "Accept": accept}
    if token and github:
        headers["Authorization"] = f"Bearer {token}"
    cached = cache.get(url) if cache is not None else None
    if cached and cached.get("etag"):
        headers["If-None-Match"] = cached["etag"]
    req = urllib.request.Request(url, headers=headers)
    try:
        with urlopen(req, TIMEOUT) as r:
            if github:
                GITHUB.learn(r.headers)
            data = json.load(r)
            if cache is not None and r.headers.get("ETag"):
                cache[url] = {"etag": r.headers["ETag"], "data": data}
            return data
    except urllib.error.HTTPError as e:
        if github:
            GITHUB.learn(e.headers)
        if e.code == 304 and cached:
            return cached["data"]
        if e.code == 404:
            raise SourceError("Repository or releases not found (is it public?)") from None
        if github and (e.code == 429 or (e.code == 403 and (e.headers.get("X-RateLimit-Remaining") == "0"
                                                             or e.headers.get("Retry-After")))):
            GITHUB.refused(e.headers)
            raise RateLimited(GITHUB.paused_until) from None
        raise SourceError(f"{e.code} {e.reason}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise SourceError(f"Could not reach {urllib.parse.urlparse(url).hostname}: {getattr(e, 'reason', e)}") from None
    except ValueError:
        raise SourceError("The server sent something that is not JSON") from None


def _asset(a):
    digest = a.get("digest") or ""                   # GitHub: "sha256:<hex>" for assets uploaded since mid-2025
    return {
        "name": a.get("name") or "",
        "url": a.get("browser_download_url") or "",
        "size": int(a.get("size") or 0),
        "sha256": digest[7:].lower() if digest.startswith("sha256:") else "",
    }


def _release(r):
    return {
        "tag": r.get("tag_name") or "",
        "name": r.get("name") or r.get("tag_name") or "",
        "prerelease": bool(r.get("prerelease")),
        "published": r.get("published_at") or r.get("created_at") or "",
        "notes": (r.get("body") or "")[:20000],
        "url": r.get("html_url") or "",
        "assets": [_asset(a) for a in r.get("assets") or []],
    }


def releases(host, owner, repo, token=None, limit=15, cache=None, routine=False):
    """Newest first, drafts left out. `routine` marks background/bulk checks, which stop earlier (see Budget)."""
    if host == "github.com":
        url = f"https://api.github.com/repos/{owner}/{repo}/releases?per_page={limit}"
        data = _get(url, token, "application/vnd.github+json", cache, routine)
    else:                                              # Forgejo / Gitea
        data = _get(f"https://{host}/api/v1/repos/{owner}/{repo}/releases?limit={limit}", cache=cache)
    if not isinstance(data, list):
        raise SourceError("Unexpected answer from the release API")
    return [_release(r) for r in data if not r.get("draft")]


def fetch_text(url, limit=1 << 20):
    """A small text asset (checksum list)."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urlopen(req, TIMEOUT) as r:
            return r.read(limit).decode("utf-8", "replace")
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise SourceError(f"Could not download {url.rsplit('/', 1)[-1]}: {getattr(e, 'reason', e)}") from None


# ---------------------------------------------------------------------------------------------------------- links
REPO_PAGES = {"releases", "tags", "tree", "blob", "commits", "issues", "wiki", "src", "-", "archive", "packages"}
FILEISH = re.compile(r"\.(json|apk|appimage|zip|gz|xz|zst|bz2|tgz|flatpak|bin|deb|rpm|7z|exe)$", re.I)
LINK_TYPES = ("file", "feed")


def is_link(url):
    """A download link or a release list, rather than a repository page ('github.com/o/r', 'o/r', '.../o/r/releases')."""
    text = (url or "").strip()
    if not text or re.fullmatch(r"[\w.-]+/[\w.-]+", text):
        return False
    u = urllib.parse.urlparse(text if "://" in text else "https://" + text)
    parts = [p for p in u.path.split("/") if p]
    if len(parts) >= 3:
        return parts[2] not in REPO_PAGES
    if parts and FILEISH.search(parts[-1]):
        return True
    return len(parts) < 2 and bool(u.query or parts)


def _probe(url):
    """Ask for one byte: enough for the headers (type, size, date) after redirects, without downloading the file.
    (A HEAD request does not work everywhere: pre-signed storage links are only valid for GET.)"""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Range": "bytes=0-0"})
    try:
        with urlopen(req, TIMEOUT) as r:
            return r.geturl(), r.headers
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise SourceError("Nothing was found at that link") from None
        raise SourceError(f"{e.code} {e.reason}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise SourceError(f"Could not reach {urllib.parse.urlparse(url).hostname}: {getattr(e, 'reason', e)}") from None


def _filename(url, final, headers):
    names = []
    for disp in (headers.get("Content-Disposition") or "",
                 *urllib.parse.parse_qs(urllib.parse.urlparse(final).query).get("response-content-disposition", [])):
        m = re.search(r"filename\*?=(?:UTF-8'')?\"?([^\";]+)", disp, re.I)
        if m:
            names.append(urllib.parse.unquote(m.group(1)))
    for u in (url, final):
        base = urllib.parse.unquote(urllib.parse.urlparse(u).path.rsplit("/", 1)[-1])
        if base:
            names.append(base)
    for n in names:
        if "." in n:
            return os.path.basename(n)
    return os.path.basename(names[0]) if names else "download"


def file_release(url):
    """The one 'release' of a fixed download link. Its version is the version in the file name when there is one,
    otherwise the date the server says the file last changed, otherwise its ETag."""
    final, h = _probe(url)
    name = _filename(url, final, h)
    size = 0
    m = re.search(r"/(\d+)$", h.get("Content-Range") or "")
    if m:
        size = int(m.group(1))
    elif (h.get("Content-Length") or "").isdigit() and h.get("Content-Length") != "1":
        size = int(h["Content-Length"])
    stamp = 0.0
    try:
        stamp = email.utils.parsedate_to_datetime(h["Last-Modified"]).timestamp() if h.get("Last-Modified") else 0.0
    except (TypeError, ValueError):
        pass
    v = re.search(r"(?<![\d.])v?(\d+(?:\.\d+){1,3})(?![\d])", name)
    etag = re.sub(r'^W/|"', "", h.get("ETag") or "")
    if v:
        tag = "v" + v.group(1)
    elif stamp:
        tag = time.strftime("%Y.%m.%d-%H%M", time.gmtime(stamp))
    elif etag:
        tag = "build-" + re.sub(r"[^\w]", "", etag)[:10]
    else:
        raise SourceError("This link gives no way to tell one build from the next (no version, date or ETag)")
    return {"tag": tag, "name": tag, "prerelease": False, "url": url, "notes": "",
            "published": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(stamp)) if stamp else "",
            "assets": [{"name": name, "url": url, "size": size, "sha256": ""}]}


def feed_releases(url, cache=None):
    """A release list in GitHub's format (a list of releases, or {"releases": [...]}) hosted anywhere."""
    data = _get(url, cache=cache)
    if isinstance(data, dict):
        data = data.get("releases") if isinstance(data.get("releases"), list) else [data]
    if not isinstance(data, list):
        raise SourceError("That link is not a list of releases")
    rels = [_release(r) for r in data if isinstance(r, dict) and r.get("tag_name") and not r.get("draft")]
    for r in rels:                    # hand-written lists do not always flag their betas
        r["prerelease"] = r["prerelease"] or bool(re.search(r"(?<![a-z])(alpha|beta|rc|pre|dev)", r["tag"], re.I))
    rels.sort(key=lambda r: r["published"], reverse=True)
    return rels


def link_releases(url, link_type, cache=None):
    if link_type == "feed":
        return feed_releases(url, cache)
    return [file_release(url)]


def detect_link(url):
    """('feed' | 'file', releases) for a link the user pasted."""
    text = url.strip() if "://" in url else "https://" + url.strip()
    if urllib.parse.urlparse(text).path.lower().endswith(".json"):
        return "feed", feed_releases(text), text
    final, h = _probe(text)
    if "json" in (h.get("Content-Type") or "").lower():
        return "feed", feed_releases(text), text
    return "file", [file_release(text)], text
