import { useEffect, useState } from "react";
import {
  Bot,
  ChevronDown,
  ChevronRight,
  ClipboardList,
  Coins,
  Cpu,
  FolderCode,
  MemoryStick,
  Network,
  KeyRound,
  Loader2,
  Settings as SettingsIcon,
  Sparkles,
  Users,
  Workflow,
} from "lucide-react";
import { api } from "../api/client";
import { useStore } from "../store/useStore";
import type { TabId } from "../store/useStore";
import CostPanel from "../components/CostPanel";
import PlanPanel from "../components/PlanPanel";
import RunningNow from "../components/RunningNow";
import RepoOverview from "../components/RepoOverview";
import { Bar, Spinner, cls, fmtCost, pollWhileVisible, useSticky } from "../components/ui";

interface SysInfo {
  version?: string;
  keychain_backend?: string;
}

type IconType = typeof Cpu;

/** fmtCost with thousands separators: $241,769.32 reads at a glance, $241769.32 does not. */
function money(c?: number | null): string {
  return c && c >= 1000
    ? `$${c.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
    : fmtCost(c);
}

/** One headline number. The tone tints the icon, the number and a soft glow in the corner. */
function Stat({
  icon: Icon,
  label,
  value,
  sub,
  tone = "brand",
  live,
}: {
  icon: IconType;
  label: string;
  value: React.ReactNode;
  sub?: string;
  tone?: "brand" | "accent" | "ok" | "warn" | "muted";
  live?: boolean;
}) {
  const t = {
    brand: ["text-brand", "bg-brand/10", "bg-brand/20"],
    accent: ["text-accent", "bg-accent/10", "bg-accent/20"],
    ok: ["text-ok", "bg-ok/10", "bg-ok/20"],
    warn: ["text-warn", "bg-warn/10", "bg-warn/25"],
    muted: ["text-muted", "bg-panel2", "bg-line/40"],
  }[tone];
  return (
    <div className="card relative overflow-hidden p-4">
      <div className={cls("pointer-events-none absolute -right-8 -top-8 h-24 w-24 rounded-full blur-2xl opacity-60", t[2])} />
      <div className="relative flex items-center gap-2">
        <span className={cls("rounded-lg p-1.5", t[0], t[1])}><Icon size={15} /></span>
        <span className="text-xs text-muted">{label}</span>
        {live && <span className="ml-auto h-2 w-2 rounded-full bg-brand animate-pulse" title="running now" />}
      </div>
      <div className={cls("relative mt-3 text-[28px] font-semibold leading-none tabular-nums tracking-tight",
                          tone === "muted" ? "text-text" : t[0])}>
        {value}
      </div>
      <div className="relative mt-1.5 text-[11px] text-muted truncate">{sub || " "}</div>
    </div>
  );
}

/** A dashboard block: a title row, then the body. Lighter than the settings Section. */
function Block({ title, desc, right, children, className }: {
  title: string; desc?: string; right?: React.ReactNode; children: React.ReactNode; className?: string;
}) {
  return (
    <div className={cls("card p-4", className)}>
      <div className="flex items-start gap-3 mb-3">
        <div className="min-w-0">
          <div className="font-semibold leading-tight">{title}</div>
          {desc && <div className="text-[11px] text-muted mt-0.5">{desc}</div>}
        </div>
        {right && <div className="ml-auto shrink-0">{right}</div>}
      </div>
      {children}
    </div>
  );
}

/** One gauge of the machine block: CPU or memory. */
function MachineCard({ icon: Icon, title, primary, value, detail }: {
  icon: IconType; title: string; primary: string; value: number; detail?: string;
}) {
  return (
    <div className="rounded-xl border border-line bg-panel2/40 p-3">
      <div className="flex items-center gap-2 mb-2">
        <Icon size={15} className="text-brand" />
        <span className="text-sm font-medium truncate flex-1">{title}</span>
        <span className="text-sm font-mono tabular-nums text-muted">{primary}</span>
      </div>
      <Bar value={value} />
      {detail && <div className="mt-1.5 text-[11px] text-muted truncate">{detail}</div>}
    </div>
  );
}

const QUICK_ACTIONS: { tab: TabId; label: string; desc: string; icon: IconType; tone: string }[] = [
  { tab: "workspace", label: "Workspace", desc: "Chat, files, git", icon: FolderCode, tone: "text-brand bg-brand/10" },
  { tab: "mission", label: "Mission Control", desc: "Every project", icon: Network, tone: "text-accent bg-accent/10" },
  { tab: "workflows", label: "Workflows", desc: "Multi-agent runs", icon: Workflow, tone: "text-ok bg-ok/10" },
  { tab: "plans", label: "Plans", desc: "Plan mode output", icon: ClipboardList, tone: "text-warn bg-warn/10" },
  { tab: "settings", label: "Settings", desc: "Keys & config", icon: SettingsIcon, tone: "text-muted bg-panel2" },
];

export default function Dashboard() {
  const setTab = useStore((s) => s.setTab);
  const stats = useStore((s) => s.stats);

  // Agent spend and live fan-out.
  const [spend, setSpend] = useState<Awaited<ReturnType<typeof api.agentSpend>> | null>(null);
  const [agentsRunning, setAgentsRunning] = useState(0);
  const [working, setWorking] = useState(0);
  // A spinner that never stops reads as broken, not as pending. The endpoint is newer than a
  // backend that has not been restarted yet, so that case gets a dash and the reason.
  const [spendErr, setSpendErr] = useState("");
  useEffect(() => {
    // Both requests are awaited together so the next tick waits for the slower of the two —
    // a poll must never leave more connections open than it has ticks.
    const tick = () => Promise.all([
      api.agentSpend().then((d) => { setSpend(d); setSpendErr(""); })
        .catch((e) => setSpendErr(/404/.test(e?.message || "") ? "restart the backend to record it"
                                                              : "not available")),
      api.liveStatus().then((r) => {
        setAgentsRunning(r.running_agents_total || 0);
        // a Codex turn files under "codex--<folder>": count each folder once
        setWorking(new Set(Object.keys(r.statuses || {}).filter((k) => r.statuses[k])
          .map((k) => k.replace(/^codex--/, ""))).size);
      }).catch(() => {}),
    ]);
    return pollWhileVisible(tick, 10000);
  }, []);
  const [info, setInfo] = useState<SysInfo | null>(null);
  // Closed by default: those dollars are an estimate of a bill nobody sends.
  const [costOpen, setCostOpen] = useSticky("dash.cost", false);

  useEffect(() => {
    let alive = true;
    api.systemInfo()
      .then((inf) => { if (alive) setInfo(inf); })
      .catch((e: any) => useStore.getState().toast(`Failed to load system info: ${e.message}`, "danger"));
    return () => {
      alive = false;
    };
  }, []);

  return (
    <div className="space-y-5 max-w-[1500px] mx-auto">
      {/* Hero */}
      <div className="card relative overflow-hidden px-5 py-5">
        <div className="pointer-events-none absolute inset-0 bg-gradient-to-br from-brand/15 via-accent/5 to-transparent" />
        <div className="pointer-events-none absolute -right-16 -top-20 h-56 w-56 rounded-full bg-accent/20 blur-3xl" />
        <div className="relative flex flex-wrap items-center gap-4">
          <span className="rounded-2xl bg-gradient-to-br from-brand to-accent p-3 text-white shadow-lg shadow-brand/20">
            <Sparkles size={24} />
          </span>
          <div className="min-w-0">
            <h1 className="text-2xl font-semibold tracking-tight">Asset Studio Light</h1>
            <p className="text-sm text-muted">Claude Code and Codex · overview</p>
          </div>
          <div className="ml-auto flex flex-wrap items-center gap-2 text-xs">
            {working > 0 && (
              <span className="chip text-brand border-brand/40 bg-brand/10">
                <Loader2 size={11} className="animate-spin" />
                {`${working} session${working === 1 ? "" : "s"} working`}
              </span>
            )}
            {info?.keychain_backend && <span className="chip"><KeyRound size={11} /> {info.keychain_backend}</span>}
            <span className={cls("chip font-mono", !info?.version && "text-muted")}>v{info?.version || "—"}</span>
          </div>
        </div>
      </div>

      {/* Headline numbers. No money here: on a subscription nobody is billed for it. The dollars
          are still computed and sit in "Cost estimate" below. */}
      <div className="grid grid-cols-2 lg:grid-cols-3 gap-4">
        <Stat
          icon={Bot}
          label="Sessions working"
          tone={working > 0 ? "brand" : "muted"}
          value={working}
          live={working > 0}
          sub={working ? "in a turn right now" : "all quiet"}
        />
        <Stat
          icon={Users}
          label="Subagents running"
          tone={agentsRunning > 0 ? "brand" : "muted"}
          value={agentsRunning}
          live={agentsRunning > 0}
          sub={agentsRunning ? "delegated right now" : "none delegated"}
        />
        <Stat
          icon={Coins}
          label="Agent turns"
          tone="muted"
          value={spend ? spend.turns.toLocaleString() : "—"}
          sub={spend ? `across ${spend.projects} project${spend.projects === 1 ? "" : "s"}` : spendErr || "loading"}
        />
      </div>

      {/* The subscriptions, and what the turns went on. */}
      <PlanPanel days={14} />

      {/* What runs, the repositories and the machine beside quick actions */}
      <div className="grid gap-5 xl:grid-cols-3 items-start">
        <div className="xl:col-span-2 space-y-5">
          <RunningNow />
          <RepoOverview />

          <Block
            title="Machine"
            desc="Live resource usage"
            right={stats ? <span className="chip">{stats.cpu_cores} cores</span>
                         : <span className="chip text-muted">no telemetry</span>}
          >
            {!stats ? (
              <div className="py-4 flex justify-center"><Spinner size={20} /></div>
            ) : (
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                <MachineCard icon={Cpu} title="CPU" primary={`${Math.round(stats.cpu_percent)}%`}
                  value={stats.cpu_percent / 100} detail={`${stats.cpu_cores} cores`} />
                <MachineCard icon={MemoryStick} title="Memory" primary={`${Math.round(stats.ram_percent)}%`}
                  value={stats.ram_percent / 100}
                  detail={`${stats.ram_used_gb.toFixed(1)} / ${stats.ram_total_gb.toFixed(1)} GB`} />
              </div>
            )}
          </Block>

          <div className="card p-0 overflow-hidden">
            <button className="w-full flex items-center gap-2 p-4 text-left" onClick={() => setCostOpen(!costOpen)}>
              {costOpen ? <ChevronDown size={16} className="text-muted" /> : <ChevronRight size={16} className="text-muted" />}
              <Coins size={16} className="text-muted" />
              <span className="font-semibold">Cost estimate</span>
              <span className="text-xs text-muted hidden sm:inline">list price · not billed on a subscription</span>
              <span className="ml-auto flex items-center gap-2 text-xs">
                {spend ? <span className="chip">agents {money(spend.total)}</span>
                       : spendErr ? <span className="chip text-muted">{spendErr}</span> : null}
                {spend?.cap?.over ? <span className="chip text-warn border-warn/40">over cap</span> : null}
              </span>
            </button>
            {costOpen && <div className="px-4 pb-4"><CostPanel spend={spend} /></div>}
          </div>
        </div>

        <div className="space-y-5">
          <Block title="Quick actions" desc="Jump into a workflow">
            <div className="grid grid-cols-2 gap-2">
              {QUICK_ACTIONS.map(({ tab, label, desc, icon: Icon, tone }) => (
                <button
                  key={tab}
                  onClick={() => setTab(tab)}
                  className="group flex items-center gap-2.5 rounded-xl border border-line bg-panel2/40 p-2.5 text-left transition-all hover:border-brand/60 hover:bg-panel2 hover:-translate-y-px"
                >
                  <span className={cls("rounded-lg p-2 transition-transform group-hover:scale-105", tone)}><Icon size={16} /></span>
                  <span className="min-w-0">
                    <span className="block text-sm font-medium leading-tight">{label}</span>
                    <span className="block text-[11px] text-muted truncate">{desc}</span>
                  </span>
                </button>
              ))}
            </div>
          </Block>

        </div>
      </div>
    </div>
  );
}
