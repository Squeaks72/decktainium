"""Decktainium: install and update apps from GitHub / Forgejo releases, from Gaming Mode.

The backend runs as the desktop user (no "root" flag): everything it installs goes into the user's home.
"""
import asyncio, os, sys

import decky

sys.path.insert(0, os.path.join(decky.DECKY_PLUGIN_DIR, "py_modules"))
from decktainium.core import Manager  # noqa: E402
from decktainium.install import InstallError  # noqa: E402
from decktainium.sources import SourceError  # noqa: E402

TICK = 300          # how often the background loop wakes up to see whether a check is due


def _error(e):
    if isinstance(e, (InstallError, SourceError, ValueError, KeyError, OSError)):
        return {"failed": True, "error": str(e).strip("'\"")}
    decky.logger.exception("unexpected error")
    return {"failed": True, "error": f"Unexpected error: {e}"}


class Plugin:
    async def _main(self):
        self.loop = asyncio.get_running_loop()

        def emit(event, *args):
            asyncio.run_coroutine_threadsafe(decky.emit(event, *args), self.loop)

        self.m = Manager(decky.DECKY_PLUGIN_SETTINGS_DIR, decky.DECKY_PLUGIN_RUNTIME_DIR, decky.DECKY_PLUGIN_LOG_DIR,
                         decky.DECKY_USER_HOME, decky.DECKY_HOME, emit=emit)
        self.m.ensure_self(decky.DECKY_PLUGIN_VERSION)
        self.worker = asyncio.create_task(self._background())
        decky.logger.info("Decktainium %s started, tracking %d projects", decky.DECKY_PLUGIN_VERSION, len(self.m.apps))

    async def _unload(self):
        if getattr(self, "worker", None):
            self.worker.cancel()
        if getattr(self, "m", None):
            self.m.cancel.set()

    async def _background(self):
        await asyncio.sleep(60)                           # let the session settle after boot
        while True:
            try:
                if self.m.due():
                    result = await asyncio.to_thread(self.m.check, None, True)
                    updates = result["updates"]
                    await self._auto_update()
                    pending = [a["name"] for a in self.m.state()["apps"] if a["update"]]
                    if updates and self.m.settings.get("notify", True):
                        await decky.emit("updates", pending)
            except Exception:
                decky.logger.exception("background check failed")
            await asyncio.sleep(TICK)

    async def _auto_update(self):
        for app_id in self.m.auto_candidates():
            try:
                result = await asyncio.to_thread(self.m.install, app_id, None, True)
                if "decky" in result:                     # the UI has to hand plugins to Decky
                    await decky.emit("decky_install", app_id, result["decky"], True)
            except Exception as e:
                decky.logger.warning("auto-update of %s failed: %s", app_id, e)
                await decky.emit("failed", app_id, str(e))

    async def _call(self, fn, *args):
        try:
            return await asyncio.to_thread(fn, *args)
        except Exception as e:
            return _error(e)

    # ---------------------------------------------------------------- called by the UI
    async def state(self):
        return await self._call(self.m.state)

    async def inspect(self, url: str, prerelease: bool = False):
        return await self._call(self.m.inspect, url, prerelease)

    async def add(self, spec: dict):
        return await self._call(self.m.add, spec)

    async def change(self, app_id: str, changes: dict):
        return await self._call(self.m.change, app_id, changes)

    async def remove(self, app_id: str, uninstall: bool = False):
        return await self._call(self.m.remove, app_id, uninstall)

    async def check(self, app_id: str = ""):
        return await self._call(self.m.check, app_id or None)

    async def install(self, app_id: str, tag: str = "", confirmed: bool = False):
        return await self._call(self.m.install, app_id, tag or None, confirmed)

    async def decky_installed(self, app_id: str, tag: str):
        return await self._call(self.m.decky_installed, app_id, tag)

    async def rollback(self, app_id: str):
        return await self._call(self.m.rollback, app_id)

    async def cancel(self):
        self.m.cancel.set()
        return True

    async def log(self, app_id: str):
        return await self._call(self.m.log, app_id)

    async def set_settings(self, changes: dict):
        return await self._call(self.m.set_settings, changes)

    async def set_token(self, token: str):
        return await self._call(self.m.set_token, token)
