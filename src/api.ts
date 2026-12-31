import { callable } from "@decky/api";

export type Kind = "appimage" | "decky" | "apk" | "flatpak" | "archive" | "binary" | "file" | "flatpak-remote";
export type Installation = "user" | "system";
export type Policy = "notify" | "auto";

export type LinkType = "file" | "feed";   // a fixed download link / a release list in GitHub's format

export interface App {
  id: string;
  host: string;               // "link" for a link source
  link?: string;
  linkType?: LinkType;
  owner: string;
  repo: string;
  name: string;
  kind: Kind;
  kindLabel: string;
  pattern: string;
  target: string;
  command: string;
  policy: Policy;
  prerelease: boolean;
  installed: string;
  installedBy: string;
  previous: string;
  skip: string;
  pinned: boolean;
  latest: string;
  tags: string[];
  notes: string;
  releaseUrl: string;
  checked: number;
  error: string;
  verified: boolean | null;
  update: boolean;
  status: string;
  canRollback: boolean;
  url: string;
  steam: boolean;             // keep an entry in the Steam library
  steamAppId: number;         // that entry (0: none yet)
  steamOwned: boolean;        // Decktainium made it (one the user made is reused and never removed)
  steamBlocked: string;       // why this project cannot have one ("" if it can)
  // kind "flatpak-remote": a Flatpak app tracked by id, checked and updated by flatpak itself
  flatpakRef?: string;        // the app id
  flatpakInstallation?: Installation;
  flatpakRemote?: string;     // the remote it came from (its origin)
}

export interface FlatpakChoice {
  id: string;
  name: string;
  version: string;
  branch: string;
  arch: string;
  origin: string;
  installation: Installation;
  tracked: boolean;           // a project already tracks it
}

export interface FlatpakInspection {
  appId: string;
  name: string;
  installed: boolean;
  installation: Installation;
  remote: string;
  version: string;            // installed ("" when not installed)
  latest: string;             // what the remote has now ("" when it could not say: see error)
  error: string;
  choices: { remote: string; installation: Installation; version: string }[];   // not installed: where it can come from
  steam: boolean;             // can have a Steam library entry
}

export interface ShortcutSpec {
  name: string;
  exe: string;
  startDir: string;
  launchOptions: string;
  compatTool?: string;
}

export interface ShortcutPlan {
  spec: ShortcutSpec | null;  // null while nothing is installed
  present: boolean;           // the recorded entry is still in Steam
  existing: number;           // an entry of the user's that already launches it
  changes: Partial<Pick<ShortcutSpec, "name" | "exe" | "startDir" | "launchOptions">>;  // to set on our entry
  stale: boolean;             // there are changes to set
}

export interface GitHubBudget {
  limit: number | null;       // requests per hour (60 without a token, 5000 with one)
  remaining: number | null;
  reset: number;              // epoch seconds when the budget refills (0: unknown)
  pausedUntil: number;        // GitHub refused: nothing is sent until then
  reserve: number;            // kept back for installs; routine checks stop here
  apps: number;               // tracked projects hosted on GitHub
  perDay: number;             // requests a day the background checks need
}

export interface State {
  apps: App[];
  settings: { checkHours: number; notify: boolean; notifyAuto: boolean };
  hasToken: boolean;
  lastCheck: number;
  kinds: Record<Kind, string>;
  paused: string;             // why the last check stopped early ("" if it did not)
  github: GitHubBudget;
}

export interface CheckResult {
  updates: string[];
  checked: number;
  reused: number;             // checked under a minute ago, so not asked again
  paused: string;
}

export interface Candidate {
  name: string;
  url: string;
  size: number;
  sha256: string;
  kind: Kind;
  score: number;
  label: string;
}

export interface Release {
  tag: string;
  name: string;
  prerelease: boolean;
  published: string;
  notes: string;
  assets: Candidate[];
}

export interface Inspection {
  host: string;
  owner: string;
  repo: string;
  name: string;
  url: string;
  link?: string;
  linkType?: LinkType;
  releases: Release[];
  suggestion: { asset: string; kind: Kind; target: string; command: string } | null;
  steamKinds: Kind[];         // kinds that can have a Steam library entry on this device
}

export interface DeckyRequest {
  artifact: string;
  name: string;
  version: string;
  sha256: string;
  tag: string;
  installed: boolean;
}

export interface InstallResult {
  done?: boolean;
  tag?: string;
  verified?: boolean;
  confirm?: { tag: string; command: string; script: string; preview: string; verified: boolean };
  decky?: DeckyRequest;
}

// Backend errors carry `failed: true` (a tracked App has an `error` field of its own).
export type Err = { failed: true; error: string };
export const isErr = (r: unknown): r is Err => typeof r === "object" && r !== null && "failed" in r;

export const getState = callable<[], State | Err>("state");
export const inspect = callable<[url: string, prerelease: boolean], Inspection | Err>("inspect");
export const flatpakChoices = callable<[], FlatpakChoice[] | Err>("flatpak_choices");
export const inspectFlatpak = callable<[appId: string, installation: string], FlatpakInspection | Err>("inspect_flatpak");
export const addApp = callable<[spec: Record<string, unknown>], App | Err>("add");
export const changeApp = callable<[id: string, changes: Record<string, unknown>], App | Err>("change");
export const removeApp = callable<[id: string, uninstall: boolean], string[] | Err>("remove");
export const check = callable<[id: string], CheckResult | Err>("check");
export const installApp = callable<[id: string, tag: string, confirmed: boolean], InstallResult | Err>("install");
export const shortcutPlan = callable<[id: string], ShortcutPlan | Err>("shortcut_plan");
export const setShortcut = callable<[id: string, appid: number, owned: boolean, applied?: ShortcutSpec],
  App | Err>("set_shortcut");
export const rollback = callable<[id: string], App | Err>("rollback");
export const cancel = callable<[], boolean>("cancel");
export const readLog = callable<[id: string], string | Err>("log");
export const setSettings = callable<[changes: Record<string, unknown>], State["settings"] | Err>("set_settings");
export const setToken = callable<[token: string], boolean | Err>("set_token");

// Decky's own installer (the same call its store uses). It shows Decky's install prompt and checks the SHA-256.
declare global {
  interface Window {
    DeckyBackend: { call<T = unknown>(route: string, ...args: unknown[]): Promise<T> };
  }
}
const INSTALL = 0;
const UPDATE = 2;

export function deckyInstall(d: DeckyRequest): Promise<unknown> {
  return window.DeckyBackend.call("utilities/install_plugin", d.artifact, d.name, d.version, d.sha256,
    d.installed ? UPDATE : INSTALL);
}
