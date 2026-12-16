import { ButtonItem, PanelSection, PanelSectionRow, showModal, staticClasses } from "@decky/ui";
import { addEventListener, definePlugin, removeEventListener } from "@decky/api";
import { useCallback, useEffect, useState } from "react";
import { FaBoxOpen } from "react-icons/fa";
import { App, cancel, check, deckyInstall, DeckyRequest, getState, isErr, State } from "./api";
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
    const events = ["progress", "installed", "updates", "failed"].map((e) => [e, addEventListener(e, () => refresh())] as const);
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
  const onUpdates = addEventListener<[names: string[]]>("updates", (names) => {
    if (names.length) toast("Updates available", names.join(", "));
  });
  const onInstalled = addEventListener<[id: string, name: string, tag: string]>("installed",
    (_id, name, tag) => toast(name, `Updated to ${tag}`));
  const onFailed = addEventListener<[id: string, error: string]>("failed", (id, error) => toast(id, error));
  const onDecky = addEventListener<[id: string, req: DeckyRequest, auto: boolean]>("decky_install",
    (_id, req) => { deckyInstall(req); });

  return {
    name: "Decktainium",
    titleView: <div className={staticClasses.Title}>Decktainium</div>,
    content: <Content />,
    icon: <FaBoxOpen />,
    onDismount() {
      removeEventListener("updates", onUpdates);
      removeEventListener("installed", onInstalled);
      removeEventListener("failed", onFailed);
      removeEventListener("decky_install", onDecky);
    },
  };
});
