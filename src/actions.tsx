import { ConfirmModal, showModal } from "@decky/ui";
import { toaster } from "@decky/api";
import { App, deckyInstall, installApp, isErr } from "./api";

export const toast = (title: string, body: string) => toaster.toast({ title, body });

/** Install or update one app; walks through the script review and Decky's prompt when needed. */
export async function runInstall(app: App, tag = "", onDone?: () => void): Promise<void> {
  const r = await installApp(app.id, tag, false);
  if (isErr(r)) {
    toast(app.name, r.error);
    return;
  }
  if (r.confirm) {
    const c = r.confirm;
    showModal(
      <ConfirmModal
        strTitle={`Run ${app.name} ${c.tag} installer?`}
        strOKButtonText="Run installer"
        strCancelButtonText="Cancel"
        bDestructiveWarning
        onOK={async () => {
          toast(app.name, `Running ${c.command}…`);
          const done = await installApp(app.id, c.tag, true);
          toast(app.name, isErr(done) ? done.error : `Installed ${c.tag}`);
          onDone?.();
        }}
        strDescription={
          <div>
            <div style={{ marginBottom: "8px" }}>
              This release installs itself by running <b>{c.command}</b> as your user.
              {c.verified ? " The download matched its published checksum." : " The release publishes no checksum, so the download could not be verified."}
              {" "}Read the script below before you continue.
            </div>
            {c.script && <div style={{ opacity: 0.7, fontSize: "12px" }}>{c.script}</div>}
            <pre style={{ maxHeight: "40vh", overflowY: "auto", fontSize: "11px", whiteSpace: "pre-wrap",
              background: "rgba(0,0,0,0.35)", padding: "8px", borderRadius: "4px" }}>{c.preview || "(not a readable script)"}</pre>
          </div>
        }
      />
    );
    return;
  }
  if (r.decky) {
    toast(app.name, "Confirm the install in Decky's prompt");
    await deckyInstall(r.decky);
    onDone?.();
    return;
  }
  toast(app.name, `Installed ${r.tag}${r.verified ? "" : " (no checksum published)"}`);
  onDone?.();
}

export function ago(seconds: number): string {
  if (!seconds) return "never";
  const d = Date.now() / 1000 - seconds;
  if (d < 90) return "just now";
  if (d < 3600) return `${Math.round(d / 60)} min ago`;
  if (d < 86400) return `${Math.round(d / 3600)} h ago`;
  return `${Math.round(d / 86400)} d ago`;
}

/** "Today 10:32 AM (just now)", "Dec 14, 9:05 PM (2 d ago)" or "never". */
export function when(seconds: number): string {
  if (!seconds) return "never";
  const t = new Date(seconds * 1000);
  const today = t.toDateString() === new Date().toDateString();
  const time = t.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  const day = today ? "Today" : t.toLocaleDateString([], { month: "short", day: "numeric" });
  return `${day} ${time} (${ago(seconds)})`;
}

/** "GitHub: 52 of 60 requests left this hour · resets 11:42" */
export function budgetLine(g: { limit: number | null; remaining: number | null; reset: number; pausedUntil: number }): string {
  const at = (t: number) => new Date(t * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  if (g.pausedUntil) return `GitHub checks paused until ${at(g.pausedUntil)} (hourly limit)`;
  if (g.limit == null || g.remaining == null) return "GitHub: no requests made yet this hour";
  return `GitHub: ${g.remaining} of ${g.limit} requests left this hour${g.reset ? ` · resets ${at(g.reset)}` : ""}`;
}

/** One-line summary of a check, for a toast. */
export function checkSummary(a: { name: string; error: string; update: boolean; latest: string; installed: string }): string {
  if (a.error) return a.error;
  if (a.update) return `Update available: ${a.latest}`;
  if (!a.installed) return a.latest ? `Latest release: ${a.latest}` : "No release found";
  return `Up to date (${a.installed})`;
}
