import { callable } from "@decky/api";

export type Kind = "appimage" | "decky" | "apk" | "flatpak" | "archive" | "binary" | "file";
export type Policy = "notify" | "auto";

export interface App {
  id: string;
  host: string;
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
}

export interface State {
  apps: App[];
  settings: { checkHours: number; notify: boolean };
  hasToken: boolean;
  lastCheck: number;
  kinds: Record<Kind, string>;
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
  releases: Release[];
  suggestion: { asset: string; kind: Kind; target: string; command: string } | null;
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
export const addApp = callable<[spec: Record<string, unknown>], App | Err>("add");
export const changeApp = callable<[id: string, changes: Record<string, unknown>], App | Err>("change");
export const removeApp = callable<[id: string, uninstall: boolean], string[] | Err>("remove");
export const check = callable<[id: string], string[] | Err>("check");
export const installApp = callable<[id: string, tag: string, confirmed: boolean], InstallResult | Err>("install");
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
