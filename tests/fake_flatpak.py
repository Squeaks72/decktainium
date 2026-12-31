"""A stand-in for the `flatpak` command, enough for Decktainium's Flatpak-remote kind.

Its world lives in $HOME/fake-flatpak.json:
  {"user"|"system": {"apps": {id: {name, version, branch, arch, origin, commit}},
                     "remotes": {name: {"options": "...", "apps": {id: {name, version, branch, arch, commit,
                                                                         history: [{version, commit}]}}}}},
   "deny": ["system"],      installations whose changes the system helper refuses
   "log": [argv, ...]}      every call, for the tests to read
"""
import json, os, sys

PATH = os.path.join(os.environ["HOME"], "fake-flatpak.json")


def fail(msg):
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(1)


def main(argv):
    with open(PATH) as f:
        world = json.load(f)
    world.setdefault("log", []).append(argv)
    with open(PATH, "w") as f:
        json.dump(world, f)
    cmd, args = argv[0], argv[1:]
    inst = next((a[2:] for a in args if a in ("--user", "--system")), "user")
    flags = {a.split("=", 1)[0]: (a.split("=", 1) + [""])[1] for a in args if a.startswith("--")}
    pos = [a for a in args if not a.startswith("-")]
    side = world.setdefault(inst, {"apps": {}, "remotes": {}})
    if cmd == "list":
        for app_id, app in side["apps"].items():
            row = dict(app, application=app_id, active=app["commit"][:12])
            print("\t".join(str(row.get(c, "")) for c in flags["--columns"].split(",")))
    elif cmd == "info":
        (ref,) = pos
        app = side["apps"].get(ref.split("/")[1] if ref.startswith("app/") else ref) or fail(f"{ref} not installed")
        print(app["commit"] if "--show-commit" in flags else app["name"])
    elif cmd == "remotes":
        for name, r in side["remotes"].items():
            print(f"{name}\t{r.get('options', inst)}")
    elif cmd == "remote-info":
        remote, ref = pos
        app_id = ref.split("/")[1] if ref.startswith("app/") else ref
        app = side["remotes"].get(remote, {}).get("apps", {}).get(app_id)
        if remote not in side["remotes"]:
            fail(f"Remote \"{remote}\" not found")
        if not app:
            fail(f"No ref matching {ref} found in remote {remote}")
        print(f"{app['name']} - an app\n\n        ID: {app_id}\n       Ref: app/{app_id}/{app['arch']}/{app['branch']}\n"
              f"      Arch: {app['arch']}\n    Branch: {app['branch']}\n   Version: {app['version']}\n"
              f"    Commit: {app['commit']}\n   Subject: Export {app_id}")
    elif cmd in ("update", "install"):
        if inst in world.get("deny", []):
            fail("Flatpak system operation Deploy not allowed for user")
        if cmd == "update":
            (ref,) = pos
            app_id = ref.split("/")[1] if ref.startswith("app/") else ref
            installed = side["apps"].get(app_id) or fail(f"{app_id} not installed")
            src = side["remotes"][installed["origin"]]["apps"][app_id]
            if flags.get("--commit"):
                build = next((h for h in src.get("history", []) if h["commit"] == flags["--commit"]), None)
                build or fail(f"Can't find commit {flags['--commit']}")
            else:
                build = src
            installed.update(version=build["version"], commit=build["commit"])
        else:
            remote, ref = pos
            app_id = ref.split("/")[1] if ref.startswith("app/") else ref
            src = side["remotes"][remote]["apps"].get(app_id) or fail(f"Nothing matches {ref} in remote {remote}")
            side["apps"][app_id] = {k: src[k] for k in ("name", "version", "branch", "arch", "commit")}
            side["apps"][app_id]["origin"] = remote
        with open(PATH, "w") as f:
            json.dump(world, f)
    else:
        fail(f"fake flatpak does not know {cmd}")


if __name__ == "__main__":
    main(sys.argv[1:])
