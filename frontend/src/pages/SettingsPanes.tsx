/**
 * Two parts of Settings:
 *
 *  - Plugins - every optional tab and background helper, on or off. A tab that is off
 *    is never mounted, so its code is never downloaded.
 *  - Claude Code - its install and sign-in on this PC. Codex has its own card.
 */
import { useEffect, useMemo, useState } from "react";
import { Download, Loader2, Lock, LogIn, RefreshCw, Shield } from "lucide-react";
import { api } from "../api/client";
import { useStore } from "../store/useStore";
import type { AgentInfo, PluginInfo } from "../types";
import type { TabId } from "../store/useStore";
import { Section, cls } from "../components/ui";

const toast = (m: string, k: "info" | "ok" | "warn" | "danger" = "info") =>
  useStore.getState().toast(m, k);

// ---------------------------------------------------------------------------
// shared bits
// ---------------------------------------------------------------------------
function Toggle({ on, disabled, onChange }: { on: boolean; disabled?: boolean; onChange: (v: boolean) => void }) {
  return (
    <button type="button" role="switch" aria-checked={on} disabled={disabled}
      onClick={() => !disabled && onChange(!on)}
      className={cls("shrink-0 w-9 h-5 rounded-full relative transition-colors",
        disabled ? "opacity-40 cursor-not-allowed" : "cursor-pointer",
        on ? "bg-brand-600" : "bg-line")}>
      <span className={cls("absolute top-0.5 w-4 h-4 rounded-full bg-white transition-all",
        on ? "left-[18px]" : "left-0.5")} />
    </button>
  );
}

// ---------------------------------------------------------------------------
// Plugins
// ---------------------------------------------------------------------------
export function PluginsSection() {
  const [plugins, setPlugins] = useState<PluginInfo[]>([]);
  const [busy, setBusy] = useState("");
  const setEnabledTabs = useStore((s) => s.setEnabledTabs);

  const load = () => api.plugins().then((r) => setPlugins(r.plugins)).catch(() => {});
  useEffect(() => { load(); }, []);

  const publish = (list: PluginInfo[]) =>
    setEnabledTabs(list.filter((p) => p.kind === "tab" && p.enabled).map((p) => p.id as TabId));

  async function flip(p: PluginInfo, v: boolean) {
    setBusy(p.id);
    try {
      const r = await api.setPlugins({ [p.id]: v });
      setPlugins(r.plugins);
      publish(r.plugins);
      toast(`${p.label} ${v ? "on" : "off"}`, v ? "ok" : "info");
    } catch (e: any) {
      toast(e?.message || "Could not save", "danger");
    } finally {
      setBusy("");
    }
  }

  const groups = useMemo(() => {
    const g = new Map<string, PluginInfo[]>();
    for (const p of plugins) g.set(p.group, [...(g.get(p.group) || []), p]);
    return [...g.entries()];
  }, [plugins]);

  const offCount = plugins.filter((p) => !p.enabled).length;

  return (
    <Section title="Plugins"
      desc="Turn off what you do not use. A tab that is off is not loaded at all, so its code is never downloaded."
      right={<span className="text-xs text-muted">{offCount ? `${offCount} off` : "all on"}</span>}>
      <div className="space-y-5">
        {groups.map(([group, items]) => (
          <div key={group}>
            <div className="text-[11px] uppercase tracking-wide text-muted mb-1.5">{group}</div>
            <div className="rounded-xl border border-line divide-y divide-line overflow-hidden">
              {items.map((p) => (
                <div key={p.id} className="flex items-start gap-3 px-3 py-2.5 bg-panel/40">
                  <div className="min-w-0 flex-1">
                    <div className="text-sm font-medium flex items-center gap-1.5">
                      {p.label}
                      {p.core && <Lock size={11} className="text-muted" />}
                      {p.kind === "service" && (
                        <span className="text-[10px] px-1.5 py-px rounded bg-panel2 text-muted border border-line">
                          background
                        </span>
                      )}
                    </div>
                    {p.desc && <div className="text-xs text-muted mt-0.5 leading-relaxed">{p.desc}</div>}
                  </div>
                  {busy === p.id
                    ? <Loader2 size={16} className="animate-spin text-muted mt-0.5" />
                    : <div className="mt-0.5">
                        <Toggle on={p.enabled} disabled={p.core}
                          onChange={(v) => flip(p, v)} />
                      </div>}
                </div>
              ))}
            </div>
          </div>
        ))}
      </div>
    </Section>
  );
}

// ---------------------------------------------------------------------------
// Claude Code
// ---------------------------------------------------------------------------
export function ClaudeAccountSection() {
  const [auth, setAuth] = useState<Awaited<ReturnType<typeof api.claudeAuth>> | null>(null);
  const [cli, setCli] = useState<Awaited<ReturnType<typeof api.claudeVersion>> | null>(null);
  const [agent, setAgent] = useState<AgentInfo | null>(null);
  const [busy, setBusy] = useState("");

  const load = () => {
    api.claudeAuth().then(setAuth).catch(() => {});
    api.claudeVersion().then(setCli).catch(() => {});
    api.missionAgents().then((r) => setAgent(r.agents.find((a) => a.id === "claude") || null)).catch(() => {});
  };
  useEffect(load, []);

  async function act(name: string, fn: () => Promise<unknown>) {
    setBusy(name);
    try { await fn(); } catch (e: any) { toast(e?.message || "Claude Code did not answer", "danger"); }
    setBusy("");
    load();
  }

  const missing = agent?.available === false;
  const signedIn = !!auth && auth.logged_in && !auth.needs_login;
  const button = "inline-flex items-center gap-1 rounded-md border border-line bg-panel2 px-2 py-1 hover:bg-line";

  return (
    <div className="card p-3 mb-3 space-y-2 text-sm">
      <div className="flex items-center gap-2">
        <span className="h-2.5 w-2.5 rounded-full shrink-0" style={{ background: agent?.color || "#d97757" }} />
        <span className="font-semibold">Claude Code</span>
        <span className="ml-auto text-xs text-muted">
          {missing ? "not installed" : cli?.version ? `Claude Code ${cli.version}` : "\u2026"}
        </span>
      </div>
      {missing && <div className="text-xs text-muted font-mono">{agent?.install_cmd}</div>}
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <Shield size={13} className={cls("shrink-0", signedIn ? "text-ok" : "text-warn")} />
        <span>{!auth ? "Checking the sign-in\u2026" : signedIn ? `Signed in${auth.plan ? ` \u00b7 ${auth.plan}` : ""}` : auth.reason || "Not signed in"}</span>
        {!!auth && !signedIn && (
          <button className={button} disabled={!!busy}
            onClick={() => act("login", async () => {
              const r = await api.claudeLogin();
              toast(r.ok ? "Opened Claude Code \u2014 finish the login in your browser"
                : r.error || `Run this in a terminal: ${r.command || "claude"}`, r.ok ? "info" : "danger");
            })}>
            <LogIn size={11} /> Sign in</button>
        )}
        <button className={button} disabled={!!busy} onClick={() => act("recheck", () => api.claudeRecheck())}>
          <RefreshCw size={11} /> Recheck</button>
        {cli?.update_available && (
          <button className={button} disabled={!!busy}
            onClick={() => act("update", async () => {
              const r = await api.claudeInstall(cli.newest);
              toast(r.ok ? `Claude Code ${r.version} installed` : r.output || "update failed", r.ok ? "ok" : "danger");
            })}>
            {busy === "update" ? <Loader2 size={11} className="animate-spin" /> : <Download size={11} />} Update to {cli.newest}</button>
        )}
      </div>
    </div>
  );
}
