"""Release lookups: GitHub, and Forgejo/Gitea hosts (Codeberg, self-hosted) through their GitHub-like API.

Only public data is read. A GitHub token is optional (it raises the API limit from 60 to 5000 requests an hour); it is
passed in by the caller from the settings folder and is never logged or returned.
"""
import functools, json, os, re, ssl, urllib.error, urllib.parse, urllib.request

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


def _get(url, token=None, accept="application/json"):
    headers = {"User-Agent": USER_AGENT, "Accept": accept}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    try:
        with urlopen(req, TIMEOUT) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise SourceError("Repository or releases not found (is it public?)") from None
        if e.code in (403, 429) and e.headers.get("X-RateLimit-Remaining") == "0":
            raise SourceError("GitHub's hourly request limit is used up; try later or add a token in Settings") from None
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


def releases(host, owner, repo, token=None, limit=15):
    """Newest first, drafts left out."""
    if host == "github.com":
        url = f"https://api.github.com/repos/{owner}/{repo}/releases?per_page={limit}"
        data = _get(url, token, "application/vnd.github+json")
    else:                                              # Forgejo / Gitea
        data = _get(f"https://{host}/api/v1/repos/{owner}/{repo}/releases?limit={limit}")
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
