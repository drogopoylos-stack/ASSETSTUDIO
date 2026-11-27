import { useEffect, useRef, useState } from "react";
import { ChevronDown, ChevronRight, Loader2, Lock, Power, RefreshCw, Square } from "lucide-react";
import { api } from "../api/client";
import { useStore } from "../store/useStore";
import type { McpGroup, RunningNow as Snapshot, StopResult } from "../types";
import { cls, pollWhileVisible } from "./ui";

// WHAT RUNS ON THIS PC FOR THE STUDIO AND ITS AGENTS, and a Stop for each (local_servers.py).
//
// Two kinds. A LOCAL SERVER listens on a port: ComfyUI, a Vite server a session started, another
// backend. An MCP HELPER is a tool server a session starts for itself — and every Claude session
// starts one copy of each server in ~/.claude.json, every Codex thread its own, so a day of work
// leaves dozens behind. The switches under each helper decide whether NEW sessions start it; a
// session that is open keeps what it started with until it is stopped here.
//
// Shown twice with the same code: in the popover on the RAM reading (compact) and on the Servers page.

export const fmtMb = (mb: number) => (mb >= 1024 ? `${(mb / 1024).toFixed(1)} GB` : `${Math.round(mb)} MB`);
const SOURCE_LABEL: Record<string, string> = { claude: "Claude", codex: "Codex", studio: "Studio" };
const SOURCE_TIP: Record<string, string> = {
  claude: "Every new Claude session starts it (~/.claude.json, user scope)",
  codex: "Every new Codex thread starts it (~/.codex/config.toml)",
  studio: "Studio chats start it (data/mcp/extra-servers.json)",
};
const base = (p: string) => (p ? p.replace(/[\\/]+$/, "").split(/[\\/]/).pop() || p : "");
const ago = (t: number) => {
  const s = Math.max(0, Date.now() / 1000 - t);
  return s < 3600 ? `${Math.round(s / 60)} min` : s < 86400 ? `${(s / 3600).toFixed(1)} h` : `${(s / 86400).toFixed(1)} days`;
};

export default function RunningNow({ compact = false }: { compact?: boolean }) {
  const [snap, setSnap] = useState<Snapshot | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [armed, setArmed] = useState(false);
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const toast = useStore((s) => s.toast);
  const armTimer = useRef<number | null>(null);

  async function load() {
    // Polled: a failure is shown once, in place, not as a toast every few seconds.
    try {
      setSnap(await api.runningNow());
      setErr("");
    } catch (e: any) {
      setErr(String(e?.message || e));
    }
  }
  useEffect(() => pollWhileVisible(load, compact ? 4000 : 5000), []); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => () => { if (armTimer.current) window.clearTimeout(armTimer.current); }, []);

  function report(r: StopResult) {
    const n = r.stopped.length;
    if (n) toast(`Stopped ${n} item${n === 1 ? "" : "s"} · about ${fmtMb(r.freed_mb)} of RAM back`, "ok");
    if (r.refused.length) toast(r.refused[0].why + (r.refused.length > 1 ? ` (+${r.refused.length - 1} more)` : ""), "warn");
    if (!n && !r.refused.length) toast("Nothing was running", "warn");
  }
  async function stop(key: string, ids: string[]) {
    setBusy(key);
    try {
      report(await api.stopRunning(ids));
    } catch (e: any) {
      toast(e.message, "danger");
    } finally {
      setBusy(null);
      load();
    }
  }
  async function stopAll() {
    // Two clicks: the first says what it will stop, the second does it.
    if (!armed) {
      setArmed(true);
      armTimer.current = window.setTimeout(() => setArmed(false), 5000);
      return;
    }
    setArmed(false);
    setBusy("__all__");
    try {
      report(await api.stopAllRunning());
    } catch (e: any) {
      toast(e.message, "danger");
    } finally {
      setBusy(null);
      load();
    }
  }
  async function toggle(g: McpGroup, source: string, enabled: boolean) {
    setBusy(`auto:${g.name}:${source}`);
    try {
      const r = await api.mcpAutostart(g.name, source, enabled);
      if (r.ok) toast(`${g.label}: ${enabled ? "starts again" : "no longer starts"} in new ${SOURCE_LABEL[source]} sessions`, "ok");
      else toast(r.error || "Could not change it", "danger");
    } catch (e: any) {
      toast(e.message, "danger");
    } finally {
      setBusy(null);
      load();
    }
  }

  if (!snap && err) {
    return (
      <div className="text-xs text-muted p-2">
        Could not read what runs: {err}. A backend that started before this update does not have this
        list yet. Restart the backend from Settings.
      </div>
    );
  }
  if (!snap) {
    return <div className="flex items-center gap-2 text-xs text-muted p-2"><Loader2 size={13} className="animate-spin" /> Reading what runs…</div>;
  }

  const servers = snap.servers;
  const mcp = snap.mcp.filter((g) => g.copies.length || g.sources.length);
  const stoppableServers = servers.filter((s) => !s.protected);
  const stoppableCopies = mcp.filter((g) => !g.protected).flatMap((g) => g.copies);
  const allMb = stoppableServers.reduce((a, s) => a + s.ram_mb, 0) + stoppableCopies.reduce((a, c) => a + c.ram_mb, 0);
  const nothing = !stoppableServers.length && !stoppableCopies.length;

  return (
    <div className={cls("text-xs font-sans", compact ? "space-y-2" : "space-y-3")}>
      <div className="flex items-center gap-2">
        <span className="font-semibold text-sm text-text">Running now</span>
        <span className="text-muted">RAM {snap.ram.used_gb.toFixed(1)} / {snap.ram.total_gb.toFixed(0)} GB</span>
        <button className="ml-auto p-1 rounded text-muted hover:text-text hover:bg-panel2" onClick={load} title="Refresh">
          <RefreshCw size={12} />
        </button>
        <button onClick={stopAll} disabled={nothing || busy === "__all__"}
          className={cls("px-2 py-1 rounded border flex items-center gap-1.5 disabled:opacity-40",
            armed ? "border-danger bg-danger/15 text-danger" : "border-line text-text hover:bg-panel2")}
          title="Stop every local server and every MCP helper below, except the Studio itself">
          {busy === "__all__" ? <Loader2 size={12} className="animate-spin" /> : <Power size={12} />}
          {armed ? `Click again: stop ${stoppableServers.length + stoppableCopies.length} (${fmtMb(allMb)})` : "Stop all"}
        </button>
      </div>

      <div>
        <div className="text-[10px] uppercase tracking-wide text-muted pb-1">Local servers</div>
        {!servers.length && <div className="text-muted px-1">None.</div>}
        {servers.map((s) => (
          <div key={s.id} className="flex items-center gap-2 px-1 py-1 rounded hover:bg-panel2">
            <span className={cls("h-2 w-2 rounded-full shrink-0", s.protected ? "bg-brand" : "bg-ok")} />
            <span className="text-text truncate" title={s.command}>{s.label}</span>
            {s.ports.slice(0, 2).map((p) => <span key={p} className="chip !py-0">:{p}</span>)}
            {s.project && <span className="text-muted truncate" title={s.project}>{base(s.project)}</span>}
            <span className="text-muted/70 shrink-0" title={`Started ${new Date(s.started * 1000).toLocaleString()}`}>
              {s.owner ? `by ${s.owner} · ` : ""}{ago(s.started)}
            </span>
            <span className="ml-auto font-mono shrink-0" title={`${fmtMb(s.private_mb)} committed`}>{fmtMb(s.ram_mb)}</span>
            {s.protected ? (
              <span className="p-1 text-muted/60" title={s.why}><Lock size={12} /></span>
            ) : (
              <button className="p-1 rounded text-muted hover:text-danger hover:bg-panel2 disabled:opacity-40"
                disabled={busy === s.id} onClick={() => stop(s.id, [s.id])} title={`Stop ${s.label}`}>
                {busy === s.id ? <Loader2 size={12} className="animate-spin" /> : <Square size={12} />}
              </button>
            )}
          </div>
        ))}
      </div>

      <div>
        <div className="text-[10px] uppercase tracking-wide text-muted pb-1">MCP helpers (tool servers the sessions start)</div>
        {!mcp.length && <div className="text-muted px-1">None configured.</div>}
        {mcp.map((g) => {
          const key = `mcp:${g.name}`;
          const isOpen = !!open[g.name];
          return (
            <div key={g.name} className="px-1 py-1 rounded hover:bg-panel2/60">
              <div className="flex items-center gap-2">
                <button className="flex items-center gap-1 text-text min-w-0" disabled={!g.copies.length}
                  onClick={() => setOpen((o) => ({ ...o, [g.name]: !o[g.name] }))}>
                  {g.copies.length ? (isOpen ? <ChevronDown size={12} /> : <ChevronRight size={12} />) : <span className="w-3" />}
                  <span className="truncate">{g.label}</span>
                </button>
                <span className={cls("shrink-0", g.copies.length ? "text-text/80" : "text-muted/60")}>
                  {g.copies.length ? `${g.copies.length} cop${g.copies.length === 1 ? "y" : "ies"}` : "not running"}
                </span>
                {g.sources.map((src) => {
                  const k = `auto:${g.name}:${src.source}`;
                  return (
                    <button key={src.source} disabled={busy === k || g.protected}
                      onClick={() => toggle(g, src.source, !src.enabled)}
                      className={cls("chip !py-0 shrink-0", src.enabled ? "text-ok border-ok/40" : "text-muted line-through")}
                      title={`${SOURCE_TIP[src.source]}. ${src.enabled ? "Click: do not start it in new sessions" : "Click: start it again in new sessions"}`}>
                      {busy === k ? <Loader2 size={10} className="animate-spin inline" /> : SOURCE_LABEL[src.source]}
                    </button>
                  );
                })}
                <span className="ml-auto font-mono shrink-0" title={`${fmtMb(g.private_mb)} committed`}>
                  {g.copies.length ? fmtMb(g.ram_mb) : ""}
                </span>
                {g.protected ? (
                  <span className="p-1 text-muted/60" title="The Studio's own tools. Sessions need it."><Lock size={12} /></span>
                ) : (
                  <button className="p-1 rounded text-muted hover:text-danger hover:bg-panel2 disabled:opacity-30"
                    disabled={!g.copies.length || busy === key}
                    onClick={() => stop(key, g.copies.map((c) => c.id))} title={`Stop every copy of ${g.label}`}>
                    {busy === key ? <Loader2 size={12} className="animate-spin" /> : <Square size={12} />}
                  </button>
                )}
              </div>
              {isOpen && g.copies.map((c) => (
                <div key={c.id} className="flex items-center gap-2 pl-5 py-0.5 text-muted">
                  <span className="truncate" title={c.project || ""}>
                    {c.owner}{c.project ? ` · ${base(c.project)}` : ""}
                  </span>
                  <span className="text-muted/70 shrink-0">{ago(c.started)}</span>
                  <span className="ml-auto font-mono shrink-0">{fmtMb(c.ram_mb)}</span>
                  {!g.protected && (
                    <button className="p-1 rounded hover:text-danger hover:bg-panel2 disabled:opacity-40"
                      disabled={busy === c.id} onClick={() => stop(c.id, [c.id])} title="Stop this copy">
                      {busy === c.id ? <Loader2 size={11} className="animate-spin" /> : <Square size={11} />}
                    </button>
                  )}
                </div>
              ))}
            </div>
          );
        })}
      </div>

      <p className="text-[11px] text-muted leading-snug">
        The green tags show which new sessions start a helper: Claude, Codex or Studio chats. Click a
        tag to switch it off or on. A stopped helper's tools stop working in the session that started it,
        and a new session starts the helper again if its tag is green. A server stopped here, such as
        ComfyUI, starts again when a job needs it. The lock marks the Studio itself.
      </p>
    </div>
  );
}
