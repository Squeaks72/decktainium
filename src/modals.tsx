import { ConfirmModal, DialogBody, DialogButton, DialogHeader, DropdownItem, Field, Focusable, ModalRoot, showModal,
  SliderField, TextField, ToggleField } from "@decky/ui";
import { useEffect, useState } from "react";
import { addApp, App, changeApp, check, FlatpakChoice, flatpakChoices, FlatpakInspection, getState, Inspection, inspect,
  inspectFlatpak, isErr, Kind, readLog, removeApp, rollback, setSettings, setToken, State } from "./api";
import { budgetLine, checkSummary, runInstall, toast, when } from "./actions";
import { dropShortcut, syncShortcut } from "./steam";

const KIND_OPTIONS: { data: Kind; label: string }[] = [
  { data: "appimage", label: "AppImage" },
  { data: "decky", label: "Decky plugin" },
  { data: "apk", label: "Android app (Lepton)" },
  { data: "flatpak", label: "Flatpak bundle" },
  { data: "archive", label: "Archive + install script" },
  { data: "binary", label: "Program (~/.local/bin)" },
  { data: "file", label: "Download only" },
];
const HAS_TARGET: Kind[] = ["appimage", "apk", "binary", "file"];
const row = { display: "flex", gap: "8px", marginTop: "12px" } as const;
const muted = { opacity: 0.7, fontSize: "12px" } as const;
const notesStyle = { maxHeight: "22vh", overflowY: "auto", whiteSpace: "pre-wrap", fontSize: "12px",
  background: "rgba(0,0,0,0.3)", padding: "8px", borderRadius: "4px" } as const;

// ------------------------------------------------------------------ add a project
export function AddModal({ closeModal, onDone }: { closeModal?: () => void; onDone: () => void }) {
  const [url, setUrl] = useState("");
  const [pre, setPre] = useState(false);
  const [busy, setBusy] = useState(false);
  const [info, setInfo] = useState<Inspection | null>(null);
  const [error, setError] = useState("");
  const [rel, setRel] = useState(0);
  const [asset, setAsset] = useState("");
  const [kind, setKind] = useState<Kind>("appimage");
  const [name, setName] = useState("");
  const [target, setTarget] = useState("");
  const [command, setCommand] = useState("");
  const [auto, setAuto] = useState(false);
  const [adopt, setAdopt] = useState(false);
  const [steam, setSteam] = useState(false);

  const lookUp = async () => {
    setBusy(true);
    setError("");
    const r = await inspect(url, pre);
    setBusy(false);
    if (isErr(r)) {
      setError(r.error);
      setInfo(null);
      return;
    }
    setInfo(r);
    setRel(0);
    setName(r.name);
    if (r.suggestion) {
      setAsset(r.suggestion.asset);
      setKind(r.suggestion.kind);
      setTarget(r.suggestion.target);
    } else {
      setError("No download in the latest release fits this device. Pick one yourself below if it should.");
    }
  };

  const release = info?.releases[rel];
  const assets = release?.assets ?? [];

  const save = async (installNow: boolean) => {
    if (!info || !release) return;
    setBusy(true);
    const r = await addApp({ url: info.url, link: info.link, linkType: info.linkType, name, kind, asset, tag: release.tag, target, command,
      policy: auto ? "auto" : "notify", prerelease: pre, adopt, adoptTag: release.tag, steam: steam && steamOk });
    setBusy(false);
    if (isErr(r)) {
      setError(r.error);
      return;
    }
    closeModal?.();
    await check(r.id);                       // fill in "Latest" straight away
    onDone();
    if (installNow) {
      await runInstall(r, release.tag, onDone);  // the entry follows the install (see syncAllShortcuts)
    } else {
      toast(r.name, adopt ? `Tracking, marked ${release.tag} as installed` : "Tracking for updates");
      if (r.steam && adopt) {                    // already installed: the entry can be made now
        const msg = await syncShortcut(r);
        if (msg) toast(r.name, msg);
        onDone();
      }
    }
  };
  const steamOk = !!info?.steamKinds?.includes(kind);

  return (
    // DialogBody is Steam's scroll container: it follows the controller's focus
    <ModalRoot closeModal={closeModal}>
      <DialogHeader>Add a project</DialogHeader>
      <DialogBody>
      <TextField label="Link"
        description="A GitHub, Codeberg or Forgejo project, a release list (.json), or a download link that always gives the newest build"
        value={url} onChange={(e) => setUrl(e.target.value)} />
      <ToggleField label="Include pre-releases" checked={pre} onChange={setPre} />
      <Focusable style={row}>
        <DialogButton disabled={busy || !url.trim()} onClick={lookUp}>{busy && !info ? "Looking up…" : "Look up releases"}</DialogButton>
        <DialogButton onClick={() => { closeModal?.(); showModal(<FlatpakAddModal onDone={onDone} />); }}>
          Flatpak app…</DialogButton>
      </Focusable>
      <div style={{ ...muted, marginTop: "6px" }}>Flatpak app: one from Flathub or another Flatpak remote, by its app id.</div>
      {error && <div style={{ color: "#ff8080", marginTop: "8px" }}>{error}</div>}
      {info?.linkType === "file" && <div style={{ ...muted, marginTop: "8px" }}>
        A download link: each new build counts as an update ({release?.tag} is the build there now).</div>}
      {info?.linkType === "feed" && <div style={{ ...muted, marginTop: "8px" }}>A release list hosted on {info.owner}.</div>}
      {info && release && (
        <>
          <DropdownItem label="Release" rgOptions={info.releases.map((r, i) => ({ data: i,
            label: `${r.tag}${r.prerelease ? " (pre-release)" : ""}` }))} selectedOption={rel}
            onChange={(o) => setRel(o.data)} />
          <DropdownItem label="Download" rgOptions={assets.map((a) => ({ data: a.name, label: a.label }))}
            selectedOption={asset} onChange={(o) => {
              setAsset(o.data);
              const a = assets.find((x) => x.name === o.data);
              if (a) setKind(a.kind);
            }} />
          <DropdownItem label="Install as" rgOptions={KIND_OPTIONS} selectedOption={kind} onChange={(o) => setKind(o.data)} />
          <TextField label="Name" value={name} onChange={(e) => setName(e.target.value)} />
          {HAS_TARGET.includes(kind) && (
            <TextField label="Install to" description="The file is replaced on each update; the old one is kept for rollback"
              value={target} onChange={(e) => setTarget(e.target.value)} />
          )}
          {kind === "archive" && (
            <TextField label="Install command (optional)"
              description="Relative to the unpacked release. Empty: install.sh or a similar script is found automatically"
              value={command} onChange={(e) => setCommand(e.target.value)} />
          )}
          {kind === "apk" && <div style={muted}>Updates replace the APK file; Lepton reinstalls it at the next launch.
            The first time, import it from the Armada Store's Android tab.</div>}
          <ToggleField label="Update automatically" checked={auto} onChange={setAuto}
            description={kind === "archive" ? "Runs each new release's install script without asking. Only for projects you trust."
              : kind === "decky" ? "Decky still shows its install prompt" : "Otherwise you get a notification"} />
          <ToggleField label={`Already installed (${release.tag})`} checked={adopt} onChange={setAdopt}
            description="Track an app you installed yourself, without downloading it again" />
          {steamOk && <ToggleField label="Add to my Steam library" checked={steam} onChange={setSteam}
            description={adopt ? "Adds an entry for it now, or reuses the one you already have"
              : "Added once it is installed, and kept right after every update"} />}
          <Focusable style={row}>
            {!adopt && <DialogButton disabled={busy || !asset} onClick={() => save(true)}>Install</DialogButton>}
            <DialogButton disabled={busy || !asset} onClick={() => save(false)}>{adopt ? "Track" : "Track only"}</DialogButton>
          </Focusable>
        </>
      )}
      </DialogBody>
    </ModalRoot>
  );
}

// ------------------------------------------------------------------ add a Flatpak app from a remote
const where = (installation: string, remote: string) => `${installation} installation, remote ${remote}`;

export function FlatpakAddModal({ closeModal, onDone }: { closeModal?: () => void; onDone: () => void }) {
  const [choices, setChoices] = useState<FlatpakChoice[] | null>(null);
  const [picked, setPicked] = useState("");          // "<installation>/<app id>" from the picker, "" to type one
  const [appId, setAppId] = useState("");
  const [info, setInfo] = useState<FlatpakInspection | null>(null);
  const [source, setSource] = useState(0);           // not installed: which remote to install it from
  const [name, setName] = useState("");
  const [auto, setAuto] = useState(false);
  const [steam, setSteam] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    flatpakChoices().then((r) => {
      if (isErr(r)) { setError(r.error); setChoices([]); } else setChoices(r);
    });
  }, []);

  const lookUp = async (id: string, installation: string) => {
    setBusy(true);
    setError("");
    setInfo(null);
    const r = await inspectFlatpak(id.trim(), installation);
    setBusy(false);
    if (isErr(r)) { setError(r.error); return; }
    setInfo(r);
    setName(r.name);
    setSource(0);
  };

  const save = async (installNow: boolean) => {
    if (!info) return;
    const from = info.installed ? undefined : info.choices[source];
    setBusy(true);
    const r = await addApp({ kind: "flatpak-remote", appId: info.appId, name, policy: auto ? "auto" : "notify",
      installation: from?.installation ?? info.installation, remote: from?.remote, steam: steam && info.steam });
    setBusy(false);
    if (isErr(r)) { setError(r.error); return; }
    closeModal?.();
    await check(r.id);
    onDone();
    if (installNow) {
      await runInstall(r, "", onDone);           // the Steam entry follows the install (see syncAllShortcuts)
      return;
    }
    toast(r.name, info.installed ? `Tracking ${info.version} (${where(info.installation, info.remote)})` : "Tracking for updates");
    if (r.steam && info.installed) {
      const msg = await syncShortcut(r);
      if (msg) toast(r.name, msg);
      onDone();
    }
  };

  const options = [{ data: "", label: choices === null ? "Reading installed apps…" : "Type an app id below" },
    ...(choices ?? []).map((c) => ({ data: `${c.installation}/${c.id}`,
      label: `${c.name} · ${c.id} (${c.installation}, ${c.origin})${c.tracked ? " · tracked" : ""}` }))];
  return (
    <ModalRoot closeModal={closeModal}>
      <DialogHeader>Add a Flatpak app</DialogHeader>
      <DialogBody>
        <div style={muted}>For apps from Flathub or another Flatpak remote. flatpak checks and installs the updates.</div>
        <DropdownItem label="Installed app" rgOptions={options} selectedOption={picked} onChange={(o) => {
          setPicked(o.data);
          if (!o.data) return;
          const [installation, id] = [o.data.slice(0, o.data.indexOf("/")), o.data.slice(o.data.indexOf("/") + 1)];
          setAppId(id);
          lookUp(id, installation);
        }} />
        <TextField label="App id" description="For example io.github.example.App" value={appId}
          onChange={(e) => { setAppId(e.target.value); setPicked(""); setInfo(null); }} />
        <Focusable style={row}>
          <DialogButton disabled={busy || !appId.trim()} onClick={() => lookUp(appId, "")}>
            {busy && !info ? "Looking up…" : "Look up"}</DialogButton>
        </Focusable>
        {error && <div style={{ color: "#ff8080", marginTop: "8px" }}>{error}</div>}
        {info && (
          <>
            <div style={{ marginTop: "10px" }}>
              {info.installed
                ? `Installed: ${info.version} (${where(info.installation, info.remote)}).` +
                  (info.latest ? ` The remote has ${info.latest}.` : "")
                : "Not installed yet. Pick where to install it from."}
            </div>
            {info.error && <div style={{ ...muted, color: "#ffbb55" }}>{info.error}</div>}
            {info.installed && info.installation === "system" && <div style={muted}>
              Installed for all users: flatpak may need an administrator to update it. If it does, Decktainium tells
              you instead of updating.</div>}
            {!info.installed && <DropdownItem label="Install from" selectedOption={source}
              rgOptions={info.choices.map((c, i) => ({ data: i, label: `${c.remote} (${c.installation}) · ${c.version}` }))}
              onChange={(o) => setSource(o.data)} />}
            <TextField label="Name" value={name} onChange={(e) => setName(e.target.value)} />
            <ToggleField label="Update automatically" checked={auto} onChange={setAuto}
              description="Otherwise you get a notification" />
            {info.steam && <ToggleField label="Add to my Steam library" checked={steam} onChange={setSteam}
              description={info.installed ? `Runs flatpak run ${info.appId}. Adds it now, or reuses the entry you already have`
                : "Added once it is installed, and kept right after every update"} />}
            <Focusable style={row}>
              {!info.installed && <DialogButton disabled={busy || !info.choices.length} onClick={() => save(true)}>
                Install</DialogButton>}
              <DialogButton disabled={busy || (!info.installed && !info.choices.length)} onClick={() => save(false)}>
                {info.installed ? "Track" : "Track only"}</DialogButton>
            </Focusable>
          </>
        )}
      </DialogBody>
    </ModalRoot>
  );
}

// ------------------------------------------------------------------ one tracked project
export function AppModal({ app, closeModal, onDone }: { app: App; closeModal?: () => void; onDone: () => void }) {
  const [a, setA] = useState(app);
  const [busy, setBusy] = useState(false);
  const [checking, setChecking] = useState(false);
  const [version, setVersion] = useState(app.latest || app.tags[0] || "");
  const [target, setTarget] = useState(app.target);
  const [command, setCommand] = useState(app.command);
  const [pattern, setPattern] = useState(app.pattern);

  const change = async (c: Record<string, unknown>) => {
    const r = await changeApp(a.id, c);
    if (isErr(r)) toast(a.name, r.error);
    else {
      setA(r);
      if (r.steam) {                             // a new install path or kind: the Steam entry follows
        const msg = await syncShortcut(r);
        if (msg) { toast(r.name, msg); await reload(); }
      }
    }
    onDone();
  };
  const act = async (fn: () => Promise<void>) => {
    setBusy(true);
    try {
      await fn();
    } finally {
      setBusy(false);
      onDone();
    }
  };
  const reload = async (): Promise<App | undefined> => {
    const s = await getState();
    const fresh = isErr(s) ? undefined : s.apps.find((x) => x.id === a.id);
    if (fresh) setA(fresh);
    return fresh;
  };
  const checkNow = async () => {
    setChecking(true);
    const r = await check(a.id);
    const fresh = await reload();
    setChecking(false);
    onDone();
    if (isErr(r)) toast(a.name, r.error);
    else if (r.paused) toast(a.name, r.paused);
    else if (r.reused) toast(a.name, `Checked under a minute ago: ${fresh ? checkSummary(fresh) : "no change"}`);
    else toast(a.name, fresh ? checkSummary(fresh) : "Checked");
  };
  const install = (tag: string) => act(async () => {
    closeModal?.();
    await runInstall(a, tag, onDone);
  });

  const remote = a.kind === "flatpak-remote";        // flatpak picks the build: no release files, versions or pre-releases
  const state = a.error ? a.error : a.update ? `Update available: ${a.installed || "not installed"} → ${a.latest}`
    : a.installed ? "Up to date" : "Not installed";
  return (
    <ModalRoot closeModal={closeModal}>
      <DialogHeader>{a.name}</DialogHeader>
      <DialogBody>
      {/* What most people open this for comes first: the actions and what changed */}
      <Focusable style={{ ...row, marginTop: 0, flexWrap: "wrap" }}>
        <DialogButton style={{ flex: 1, minWidth: "40%" }} disabled={busy || !a.latest} onClick={() => install(a.latest)}>
          {a.update ? `Update to ${a.latest}` : a.installed ? "Reinstall" : "Install"}
        </DialogButton>
        <DialogButton style={{ flex: 1 }} disabled={busy || checking} onClick={checkNow}>{checking ? "Checking…" : "Check now"}</DialogButton>
        {a.update && <DialogButton style={{ flex: 1 }} disabled={busy} onClick={() => change({ skip: a.latest })}>
          Skip {a.latest}</DialogButton>}
      </Focusable>
      <div style={{ marginTop: "10px", color: a.error ? "#ff8080" : undefined }}>
        {a.status || state} <span style={muted}>· checked {checking ? "now…" : when(a.checked)}</span>
      </div>
      {a.notes && (
        <>
          <div style={{ ...muted, marginTop: "10px", marginBottom: "4px" }}>What's new in {a.latest}</div>
          {/* focusable so the controller can stop on it; the box scrolls with the mouse or a finger */}
          <Focusable style={notesStyle} onActivate={() => {}}>{a.notes}</Focusable>
        </>
      )}
      <Field focusable label="Installed" bottomSeparator="none">
        {a.installed || "—"}{a.verified === false ? " (unverified)" : ""}
      </Field>
      <Field focusable label="Latest" bottomSeparator="none">{a.latest || "—"}</Field>
      <Field focusable label={a.kindLabel} bottomSeparator="none">
        <span style={{ ...muted, wordBreak: "break-all" }}>{a.url}</span>
      </Field>
      {a.canRollback && <Focusable style={row}><DialogButton disabled={busy} onClick={() => act(async () => {
        const r = await rollback(a.id);
        if (isErr(r)) toast(a.name, r.error);
        else { setA(r); toast(a.name, `Back to ${r.installed}`); }
      })}>Roll back to {a.previous}</DialogButton></Focusable>}
      <ToggleField label="Update automatically" checked={a.policy === "auto"}
        description={a.kind === "archive" ? "Runs each new release's install script without asking" : undefined}
        onChange={(v) => change({ policy: v ? "auto" : "notify" })} />
      {!remote && <ToggleField label="Include pre-releases" checked={a.prerelease} onChange={(v) => change({ prerelease: v })} />}
      <ToggleField label="Pause updates for this app" checked={a.pinned} onChange={(v) => change({ pinned: v })} />
      {!a.steamBlocked && <ToggleField label="Add to my Steam library" checked={a.steam}
        description={a.steam && a.steamAppId ? (a.steamOwned ? "In your library. Updates keep using the same entry."
          : "Uses the Steam entry you already had. Untick to stop managing it; your entry stays.")
          : a.steam ? "Added once it is installed"
          : "Keeps an entry for it in your Steam library, added and kept up to date for you"}
        onChange={(v) => act(async () => {
          const r = await changeApp(a.id, { steam: v });
          if (isErr(r)) { toast(a.name, r.error); return; }
          if (v) {
            const msg = await syncShortcut(r);
            if (msg) toast(a.name, msg);
          } else {
            await dropShortcut(r);
            if (r.steamOwned) toast(a.name, "Removed from your Steam library");
          }
          await reload();
        })} />}
      {!remote && a.tags.length > 0 && (
        <Focusable style={{ display: "flex", gap: "8px", alignItems: "flex-end" }}>
          <div style={{ flex: 1 }}>
            <DropdownItem label="Install a specific version" rgOptions={a.tags.map((t) => ({ data: t, label: t }))}
              selectedOption={version} onChange={(o) => setVersion(o.data)} />
          </div>
          <DialogButton style={{ width: "auto", marginBottom: "8px" }} disabled={busy || !version}
            onClick={() => install(version)}>Install</DialogButton>
        </Focusable>
      )}
      {!remote && <DropdownItem label="Installed version is" description="Correct it if you updated the app yourself"
        rgOptions={[{ data: "", label: "not installed" }, ...a.tags.map((t) => ({ data: t, label: t }))]}
        selectedOption={a.installed} onChange={(o) => change({ installed: o.data })} />}
      {HAS_TARGET.includes(a.kind) && <TextField label="Install to" value={target} onChange={(e) => setTarget(e.target.value)}
        onBlur={() => target !== a.target && change({ target })} />}
      {a.kind === "archive" && <TextField label="Install command" description="Empty: found automatically" value={command}
        onChange={(e) => setCommand(e.target.value)} onBlur={() => command !== a.command && change({ command })} />}
      {!remote && <TextField label="Download name pattern" description="Regular expression for the release file" value={pattern}
        onChange={(e) => setPattern(e.target.value)} onBlur={() => pattern !== a.pattern && change({ pattern })} />}
      <Focusable style={row}>
        {a.kind === "archive" && <DialogButton onClick={async () => {
          const text = await readLog(a.id);
          showModal(<ModalRoot><pre style={{ ...notesStyle, maxHeight: "60vh" }}>
            {isErr(text) ? text.error : text || "No install has run yet."}</pre></ModalRoot>);
        }}>Install log</DialogButton>}
        <DialogButton onClick={() => showModal(<ConfirmModal strTitle={`Stop tracking ${a.name}?`}
          strDescription={(HAS_TARGET.includes(a.kind) ? `Delete ${a.target} as well, or keep the file?`
            : "Decktainium forgets it. Whatever it installed stays where it is.") +
            (a.steamOwned && a.steamAppId ? " The Steam library entry Decktainium made for it is removed." : "")}
          strOKButtonText={HAS_TARGET.includes(a.kind) ? "Delete file too" : "Stop tracking"}
          strMiddleButtonText={HAS_TARGET.includes(a.kind) ? "Keep file" : undefined}
          bDestructiveWarning
          onOK={async () => {
            await dropShortcut(a);               // nothing keeps an untracked entry right, so ours goes with it
            await removeApp(a.id, HAS_TARGET.includes(a.kind)); closeModal?.(); onDone();
          }}
          onMiddleButton={async () => { await dropShortcut(a); await removeApp(a.id, false); closeModal?.(); onDone(); }} />)}>
          Remove…
        </DialogButton>
      </Focusable>
      </DialogBody>
    </ModalRoot>
  );
}

// ------------------------------------------------------------------ update several at once
export function UpdatesModal({ apps, closeModal, onDone }: { apps: App[]; closeModal?: () => void; onDone: () => void }) {
  const [skip, setSkip] = useState<Set<string>>(new Set());
  const chosen = apps.filter((a) => !skip.has(a.id));
  const run = async () => {
    closeModal?.();
    let done = 0;
    for (const a of chosen) {
      toast("Decktainium", `Updating ${a.name} (${++done} of ${chosen.length})`);
      await runInstall(a, a.latest, onDone);
    }
    onDone();
  };
  return (
    <ModalRoot closeModal={closeModal}>
      <DialogHeader>Update {apps.length === 1 ? "1 project" : `${apps.length} projects`}</DialogHeader>
      <DialogBody>
        <div style={muted}>Untick any you want to leave for now. They stay on the list for next time.</div>
        <Focusable style={{ ...row, marginBottom: "8px" }}>
          <DialogButton disabled={!chosen.length} onClick={run}>
            {chosen.length ? `Update ${chosen.length === apps.length ? "all " : ""}${chosen.length}` : "Nothing selected"}
          </DialogButton>
          <DialogButton onClick={() => closeModal?.()}>Cancel</DialogButton>
        </Focusable>
        {apps.map((a) => (
          <ToggleField key={a.id} label={a.name} checked={!skip.has(a.id)}
            description={`${a.installed || "not installed"} → ${a.latest} · ${a.kindLabel}` +
              (a.kind === "archive" ? " · runs its install script" : a.kind === "decky" ? " · Decky asks to confirm"
                : a.kind === "flatpak-remote" && a.flatpakInstallation === "system" ? " · may need an administrator" : "")}
            onChange={(on) => setSkip((old) => {
              const next = new Set(old);
              if (on) next.delete(a.id); else next.add(a.id);
              return next;
            })} />
        ))}
      </DialogBody>
    </ModalRoot>
  );
}

// ------------------------------------------------------------------ settings
export function SettingsModal({ state, closeModal, onDone }: { state: State; closeModal?: () => void; onDone: () => void }) {
  const [hours, setHours] = useState(state.settings.checkHours);
  const [notify, setNotify] = useState(state.settings.notify);
  const [notifyAuto, setNotifyAuto] = useState(state.settings.notifyAuto);
  const [token, setTok] = useState("");
  const [hasToken, setHasToken] = useState(state.hasToken);
  return (
    <ModalRoot closeModal={closeModal}>
      <DialogHeader>Decktainium settings</DialogHeader>
      <DialogBody>
      <SliderField label="Check for updates every" value={hours} min={1} max={48} step={1} showValue
        valueSuffix=" h" onChange={(v) => { setHours(v); setSettings({ checkHours: v }).then(onDone); }} />
      <Field focusable label="GitHub budget" description={
        `${state.github.apps} tracked project${state.github.apps === 1 ? "" : "s"} on GitHub · about ${Math.round(state.github.apps * 24 / hours)} requests a day for checks. ` +
        `Checks stop ${state.github.reserve} requests early so installs still work, and wait for the hourly reset if needed.` +
        (state.github.apps > (state.hasToken ? 4000 : 50) ? " That is a lot for one hour: consider a token." : "")}>
        {budgetLine(state.github)}
      </Field>
      <ToggleField label="Notify me when an update is available" checked={notify}
        description="Once for each new version, after the background check"
        onChange={(v) => { setNotify(v); setSettings({ notify: v }).then(onDone); }} />
      <ToggleField label="Notify me when an app updated itself" checked={notifyAuto}
        description="For apps set to update automatically"
        onChange={(v) => { setNotifyAuto(v); setSettings({ notifyAuto: v }).then(onDone); }} />
      <TextField label="GitHub token (optional)" bIsPassword value={token} onChange={(e) => setTok(e.target.value)}
        description={hasToken ? "A token is saved. Without one GitHub allows 60 checks an hour, plenty for a few dozen apps."
          : "Only needed if you track many projects. A token with no scopes is enough; it stays on this device."} />
      <Focusable style={row}>
        <DialogButton disabled={!token} onClick={async () => {
          const r = await setToken(token);
          if (isErr(r)) toast("Decktainium", r.error);
          else { setTok(""); setHasToken(true); toast("Decktainium", "Token saved"); onDone(); }
        }}>Save token</DialogButton>
        {hasToken && <DialogButton onClick={async () => {
          await setToken("");
          setHasToken(false);
          onDone();
        }}>Remove token</DialogButton>}
      </Focusable>
      </DialogBody>
    </ModalRoot>
  );
}
