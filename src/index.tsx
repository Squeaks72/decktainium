import { ButtonItem, Navigation, PanelSection, PanelSectionRow, QuickAccessTab, showModal, staticClasses } from "@decky/ui";
import { toaster } from "@decky/api";
import { addEventListener, definePlugin, removeEventListener } from "@decky/api";
import { useCallback, useEffect, useState } from "react";
import { FaBoxOpen } from "react-icons/fa";
import { App, cancel, check, deckyInstall, DeckyRequest, getState, isErr, State } from "./api";
import { syncAllShortcuts } from "./steam";
import { budgetLine, toast, when } from "./actions";
import { AddModal, AppModal, SettingsModal, UpdatesModal } from "./modals";

function describe(a: App): string {
  if (a.status) return a.status;
  if (a.error) return a.error;
  if (a.pinned) return `${a.installed || "not installed"} · paused`;
  if (a.update) return `${a.installed || "not installed"} → ${a.latest}`;
  if (!a.installed) return a.latest ? `not installed · ${a.latest} available` : "not installed";
  return `${a.installed} · up to date`;
}

function Content() {
  const [state, setState] = useState<State | null>(null);
  const [error, setError] = useState("");
  const [checking, setChecking] = useState(false);

  const refresh = useCallback(async () => {
    const s = await getState();
    if (isErr(s)) setError(s.error);
    else { setState(s); setError(""); }
  }, []);

  useEffect(() => {
    refresh();
    const events = ["progress", "installed", "updates", "auto_updated", "failed"].map((e) => [e, addEventListener(e, () => refresh())] as const);
    return () => events.forEach(([e, l]) => removeEventListener(e, l));
  }, [refresh]);

  const checkAll = async () => {
    setChecking(true);
    const r = await check("");
    setChecking(false);
    await refresh();
    if (isErr(r)) {
      toast("Decktainium", r.error);
      return;
    }
    const n = r.updates.length;
    const what = n ? `${n} update${n > 1 ? "s" : ""} available` : "Everything is up to date";
    const reused = r.reused ? ` · ${r.reused} checked a moment ago` : "";
    toast("Decktainium", r.paused ? `${what} so far. ${r.paused}` : `${what} (${r.checked} checked${reused})`);
  };

  const apps = state?.apps ?? [];
  const updates = apps.filter((a) => a.update);
  const busy = apps.some((a) => a.status);

  return (
    <>
      <PanelSection title={updates.length ? `${updates.length} update${updates.length > 1 ? "s" : ""}` : "Updates"}>
        {error && <PanelSectionRow><div style={{ color: "#ff8080" }}>{error}</div></PanelSectionRow>}
        <PanelSectionRow>
          <ButtonItem layout="below" disabled={checking} onClick={checkAll}
            description={`Last check: ${when(state?.lastCheck ?? 0)}`}>
            {checking ? "Checking…" : "Check for updates"}
          </ButtonItem>
        </PanelSectionRow>
        {updates.length > 0 && (
          <PanelSectionRow>
            <ButtonItem layout="below" disabled={busy}
              description={updates.map((a) => a.name).join(", ")}
              onClick={() => showModal(<UpdatesModal apps={updates} onDone={refresh} />)}>
              Update all ({updates.length})…
            </ButtonItem>
          </PanelSectionRow>
        )}
        {state && (
          <PanelSectionRow>
            <div style={{ fontSize: "12px", opacity: 0.75, color: state.github.pausedUntil || state.paused ? "#ffbb55" : undefined }}>
              {state.paused || budgetLine(state.github)}
            </div>
          </PanelSectionRow>
        )}
        {busy && (
          <PanelSectionRow>
            <ButtonItem layout="below" onClick={() => cancel()}>Cancel download</ButtonItem>
          </PanelSectionRow>
        )}
      </PanelSection>
      <PanelSection title="Projects">
        {apps.map((a) => (
          <PanelSectionRow key={a.id}>
            <ButtonItem layout="below" description={describe(a)}
              onClick={() => showModal(<AppModal app={a} onDone={refresh} />)}>
              {a.update ? "● " : ""}{a.name}
            </ButtonItem>
          </PanelSectionRow>
        ))}
        <PanelSectionRow>
          <ButtonItem layout="below" onClick={() => showModal(<AddModal onDone={refresh} />)}>Add a project…</ButtonItem>
        </PanelSectionRow>
        {state && (
          <PanelSectionRow>
            <ButtonItem layout="below" onClick={() => showModal(<SettingsModal state={state} onDone={refresh} />)}>
              Settings
            </ButtonItem>
          </PanelSectionRow>
        )}
      </PanelSection>
    </>
  );
}

export default definePlugin(() => {
  // These live as long as the plugin, so notifications arrive while the menu is closed.
  // Steam toasts; tapping one opens Decky's menu, where the Decktainium panel shows the details
  const notify = (title: string, body: string) => toaster.toast({
    title, body, icon: <FaBoxOpen />, duration: 6000, playSound: true, showToast: true,
    onClick: () => Navigation.OpenQuickAccessMenu(QuickAccessTab.Decky),
  });
  type Pending = { name: string; installed: string; latest: string };
  type Done = { name: string; from: string; to: string };
  const change = (from: string, to: string) => (from ? `${from} → ${to}` : to);

  const onUpdates = addEventListener<[fresh: Pending[]]>("updates", (fresh) => {
    if (fresh.length === 1) notify("Update available", `${fresh[0].name}: ${change(fresh[0].installed, fresh[0].latest)}`);
    else if (fresh.length) notify(`${fresh.length} updates available`, fresh.map((a) => a.name).join(", "));
  });
  const onAuto = addEventListener<[done: Done[]]>("auto_updated", (done) => {
    if (done.length === 1) notify("Updated automatically", `${done[0].name}: ${change(done[0].from, done[0].to)}`);
    else if (done.length) notify(`${done.length} apps updated automatically`, done.map((a) => `${a.name} ${a.to}`).join(", "));
  });
  const onFailed = addEventListener<[name: string, error: string]>("failed",
    (name, error) => notify(`${name}: update failed`, error));
  const onDecky = addEventListener<[id: string, req: DeckyRequest, auto: boolean]>("decky_install",
    (_id, req) => { deckyInstall(req); });
  // Steam library entries: whatever was installed while the UI was away, then after every install
  const shortcuts = () => syncAllShortcuts(notify);
  const onInstalled = addEventListener("installed", () => { shortcuts(); });
  const startup = setTimeout(shortcuts, 5000);

  return {
    name: "Decktainium",
    titleView: <div className={staticClasses.Title}>Decktainium</div>,
    content: <Content />,
    icon: <FaBoxOpen />,
    onDismount() {
      removeEventListener("updates", onUpdates);
      removeEventListener("auto_updated", onAuto);
      removeEventListener("failed", onFailed);
      removeEventListener("decky_install", onDecky);
      removeEventListener("installed", onInstalled);
      clearTimeout(startup);
    },
  };
});
