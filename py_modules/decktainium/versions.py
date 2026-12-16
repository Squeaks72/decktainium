"""Comparing release tags: v1.2.10 > v1.2.9, 1.0.0 > 1.0.0-beta.39 > 1.0.0-beta.4, dates and plain numbers too."""
import re

_PRE = {"dev": 0, "alpha": 1, "a": 1, "beta": 2, "b": 2, "pre": 3, "preview": 3, "rc": 4}


def key(tag):
    """A sort key: numeric parts first, a pre-release sorts before the release it leads to."""
    tag = (tag or "").strip().lower()
    tag = re.sub(r"^[^0-9]*", "", tag)               # "v1.2", "release-1.2", "Thor-Ergo 1.0"
    m = re.match(r"(\d+(?:[._]\d+)*)(.*)", tag)
    if not m:
        return ((), (9, ()), tag)
    nums = tuple(int(x) for x in re.split(r"[._]", m.group(1)))
    nums = nums + (0,) * (4 - len(nums)) if len(nums) < 4 else nums
    rest = m.group(2)
    # "-beta.39", "rc1", "b2"; but not the "a" of "-arm64"
    pm = re.search(r"(?:^|[^a-z])(dev|alpha|beta|preview|pre|rc|a|b)[.-]?(\d*)(?![a-z])", rest)
    if pm:
        pre = (_PRE[pm.group(1)], (int(pm.group(2)) if pm.group(2) else 0,))
    else:
        pre = (9, ())                                 # a final release
    return (nums, pre, rest)


def newer(a, b):
    """True if tag a is newer than tag b (b may be None: anything beats nothing)."""
    if not b:
        return bool(a)
    if not a:
        return False
    return key(a) > key(b)


def is_prerelease_tag(tag):
    return key(tag)[1][0] != 9
