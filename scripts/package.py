#!/usr/bin/env python3
"""Build out/Decktainium-v<version>.zip (+ .sha256) in the layout Decky installs: Decktainium/<plugin files>.

Only an explicit list of files goes in: no settings, caches, source maps or anything else from the working tree.
Run `pnpm build` first (or `pnpm package`, which does both).
"""
import hashlib, json, os, sys, zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FILES = ["plugin.json", "package.json", "main.py", "LICENSE", "README.md", "dist/index.js"]


def main():
    os.chdir(ROOT)
    version = json.load(open("package.json"))["version"]
    if not os.path.isfile("dist/index.js"):
        sys.exit("dist/index.js is missing: run `pnpm build` first")
    files = list(FILES)
    for d, _, names in os.walk("py_modules"):
        files += [os.path.join(d, n) for n in sorted(names) if n.endswith(".py")]
    os.makedirs("out", exist_ok=True)
    out = f"out/Decktainium-v{version}.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for f in files:
            z.write(f, f"Decktainium/{f}")
    digest = hashlib.sha256(open(out, "rb").read()).hexdigest()
    with open(out + ".sha256", "w") as f:
        f.write(f"{digest}  {os.path.basename(out)}\n")
    print(out, digest)


if __name__ == "__main__":
    main()
