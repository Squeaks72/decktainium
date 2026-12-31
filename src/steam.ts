// The Steam library entry of a project: made, reused, repointed and removed through Steam's own API,
// the way the Armada Store does it (the file runs through armada-game-launch; Android apps through Lepton).
import { App, changeApp, getState, isErr, setShortcut, ShortcutPlan, shortcutPlan } from "./api";

declare const appStore: { GetAppOverviewByAppID(appid: number): unknown } | undefined;
const steam = () => (window as any).SteamClient?.Apps;
const quoted = (p: string) => (p.startsWith('"') ? p : `"${p}"`);
const busy = new Set<string>();                  // never two passes at once for one project: that would add it twice

// Steam writes shortcuts.vdf a moment after a change, so its own list is asked as well before calling an entry gone.
function inSteam(appid: number): boolean {
  try {
    return !!appStore?.GetAppOverviewByAppID(appid);
  } catch {
    return false;
  }
}

// Steam keeps launch options per app; shortcuts have their own setter on most clients, the general one on others
function setLaunchOptions(client: any, appid: number, options: string) {
  if (client.SetShortcutLaunchOptions) client.SetShortcutLaunchOptions(appid, options);
  else client.SetAppLaunchOptions?.(appid, options);
}

function applyChanges(client: any, appid: number, c: ShortcutPlan["changes"]): string {
  if (c.name !== undefined) client.SetShortcutName?.(appid, c.name);
  if (c.exe !== undefined) client.SetShortcutExe?.(appid, quoted(c.exe));
  if (c.startDir !== undefined) client.SetShortcutStartDir?.(appid, quoted(c.startDir));
  if (c.launchOptions !== undefined) setLaunchOptions(client, appid, c.launchOptions);
  return c.exe !== undefined || c.launchOptions !== undefined ? "Steam entry now opens the new install"
    : "Steam entry renamed";
}

/** Bring the project's entry in line with its setting. Returns what changed, for a toast ("" if nothing did). */
export async function syncShortcut(a: App): Promise<string> {
  if (!a.steam || busy.has(a.id)) return "";
  if (a.steamBlocked) {                          // it became a kind Steam cannot start (e.g. a Decky plugin)
    await dropShortcut(a);
    await changeApp(a.id, { steam: false });
    return a.steamOwned ? "Removed from your Steam library: Steam cannot start this kind of download" : "";
  }
  busy.add(a.id);
  try {
    const plan = await shortcutPlan(a.id);
    if (isErr(plan)) return plan.error;
    const s = plan.spec;
    if (!s) return "";                           // nothing installed yet: the install brings it here again
    const client = steam();
    if (!client?.AddShortcut) return "Steam's shortcut controls are not available";
    if (a.steamAppId && (plan.present || inSteam(a.steamAppId))) {
      // an update moved or renamed what it launches, or the project was renamed: our own entry follows
      if (!a.steamOwned || !Object.keys(plan.changes ?? {}).length) return "";
      const msg = applyChanges(client, a.steamAppId, plan.changes);
      await setShortcut(a.id, a.steamAppId, true, s);
      return msg;
    }
    if (a.steamAppId) {                          // removed in Steam: the user's choice, so stop keeping one
      await setShortcut(a.id, 0, false);
      await changeApp(a.id, { steam: false });
      return "";
    }
    if (plan.existing) {
      await setShortcut(a.id, plan.existing, false);
      return "Using the Steam entry you already have";
    }
    const appid = Number(await client.AddShortcut(s.name, s.exe, s.startDir, s.launchOptions));
    if (!appid) return "Steam did not create the entry";
    await setShortcut(a.id, appid, true, s);     // recorded first: a failure below must not lead to a second entry
    try {
      client.SetShortcutName?.(appid, s.name);   // new entries come up named after the file
      if (s.launchOptions) setLaunchOptions(client, appid, s.launchOptions);   // AddShortcut drops them
      if (s.compatTool) await client.SpecifyCompatTool?.(appid, s.compatTool);
    } catch {
      /* the entry exists; Steam keeps whatever it already set */
    }
    return "Added to your Steam library";
  } catch (e) {
    return `Steam entry: ${e}`;
  } finally {
    busy.delete(a.id);
  }
}

/** Forget the entry; remove it from Steam only if Decktainium made it. */
export async function dropShortcut(a: App): Promise<void> {
  if (a.steamOwned && a.steamAppId) {
    try {
      steam()?.RemoveShortcut?.(a.steamAppId);
    } catch {
      /* already gone */
    }
  }
  if (a.steamAppId) await setShortcut(a.id, 0, false);
}

/** Every project that should have an entry: on start-up and after installs (an auto-update can run unseen). */
export async function syncAllShortcuts(say: (name: string, msg: string) => void): Promise<void> {
  const st = await getState();
  if (isErr(st)) return;
  for (const a of st.apps.filter((x) => x.steam)) {
    const msg = await syncShortcut(a);
    if (msg) say(a.name, msg);
  }
}
