#!/usr/bin/env python3
"""Refuse to commit or publish anything that looks like a secret or private detail.

    scripts/secret-scan.py            scan the staged changes (pre-commit hook)
    scripts/secret-scan.py --all      scan every tracked file (CI, before a release)

Install the hook once per clone:  ln -sf ../../scripts/secret-scan.py .git/hooks/pre-commit

Patterns cover access tokens and keys, private-network addresses, Tailscale names and e-mail addresses (GitHub's
no-reply addresses are allowed). A line that really must contain a match can end with the marker
`secret-scan: allow`.
"""
import re, subprocess, sys

PATTERNS = {
    "GitHub token": r"\b(gh[opusr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})\b",
    "GitLab token": r"\bglpat-[A-Za-z0-9_-]{20,}\b",
    "AWS key": r"\bAKIA[0-9A-Z]{16}\b",
    "Slack token": r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b",
    "OpenAI/Anthropic key": r"\bsk-(ant-)?[A-Za-z0-9_-]{24,}\b",
    "private key": r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    "bearer/basic auth": r"(?i)\bauthorization:\s*(bearer|basic|token)\s+[A-Za-z0-9._~+/=-]{12,}",
    "password assignment": r"(?i)\b(password|passwd|secret|api[_-]?key|token)\s*[:=]\s*['\"][^'\"\s]{8,}['\"]",
    "Tailscale address": r"\b100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3}\b",
    "Tailscale name": r"\b[a-z0-9-]+\.tail[0-9a-f]{4,}\.ts\.net\b",
    "private IPv4": r"\b(10\.\d{1,3}|192\.168|172\.(1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}\b",
    "e-mail address": r"\b[A-Za-z0-9._%+-]+@(?!users\.noreply\.github\.com\b|noreply\.)[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b",
}
ALLOW = "secret-scan: allow"
SKIP_FILES = {"pnpm-lock.yaml", "package-lock.json"}       # integrity hashes, registry URLs


def git(*args):
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout


def staged_lines():
    """Added lines of the staged diff, as (file, line number, text)."""
    out, path, num = [], None, 0
    for line in git("diff", "--cached", "--unified=0", "--no-color", "--diff-filter=ACMR").splitlines():
        if line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else None
        elif line.startswith("@@"):
            num = int(re.search(r"\+(\d+)", line).group(1))
        elif line.startswith("+") and path:
            out.append((path, num, line[1:]))
            num += 1
    return out


def all_lines():
    out = []
    for path in git("ls-files").splitlines():
        try:
            with open(path, encoding="utf-8") as f:
                out += [(path, i, l.rstrip("\n")) for i, l in enumerate(f, 1)]
        except (UnicodeDecodeError, OSError):
            pass                                    # binary files (icons) are not scanned
    return out


def scan(lines):
    found = []
    for path, num, text in lines:
        if path.split("/")[-1] in SKIP_FILES or path == "scripts/secret-scan.py" or ALLOW in text:
            continue
        for name, pattern in PATTERNS.items():
            if re.search(pattern, text):
                found.append(f"{path}:{num}: {name}")
    return found


def main():
    found = scan(all_lines() if "--all" in sys.argv else staged_lines())
    if found:
        print("secret-scan: possible secrets or private details, nothing was committed:", file=sys.stderr)
        print("\n".join("  " + f for f in found), file=sys.stderr)
        print(f"Remove them, or end the line with '{ALLOW}' if it is really safe to publish.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
