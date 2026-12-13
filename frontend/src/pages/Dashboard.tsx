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
  Settings as SettingsIcon,
  Sparkles,
  Users,
  Workflow,
} from "lucide-react";
import { api } from "../api/client";
import { useStore } from "../store/useStore";
import type { TabId } from "../store/useStore";
import { Bar, Section, cls, fmtCost, pollWhileVisible, useSticky } from "../components/ui";
import CostPanel from "../components/CostPanel";
import PlanPanel from "../components/PlanPanel";
import RepoOverview from "../components/RepoOverview";

interface SysInfo {
  version?: string;
  keychain_backend?: string;
}

type IconType = typeof Cpu;

function StatCard({
  icon: Icon,
  label,
  value,
  sub,
  tone,
}: {
  icon: IconType;
  label: string;
  value: React.ReactNode;
  sub?: string;
  tone?: string;
}) {
  return (
    <div className="card p-4 flex items-start gap-3">
      <div className={cls("rounded-lg bg-panel2 p-2", tone || "text-brand")}>
        <Icon size={20} />
      </div>
      <div className="min-w-0">
        <div className="text-xs text-muted">{label}</div>
        <div className={cls("text-2xl font-semibold leading-tight tabular-nums", tone)}>{value}</div>
        {sub && <div className="text-[11px] text-muted mt-0.5 truncate">{sub}</div>}
      </div>
    </div>
  );
}

function MachineCard({
  icon: Icon,
  title,
  primary,
  value,
  detail,
}: {
  icon: IconType;
  title: string;
  primary: string;
  value: number; // 0..1
  detail?: string;
}) {
  return (
    <div className="card p-4">
      <div className="flex items-center gap-2 mb-2">
        <Icon size={16} className="text-brand" />
        <span className="text-sm font-medium truncate flex-1">{title}</span>
        <span className="text-sm font-mono tabular-nums text-muted">{primary}</span>
      </div>
      <Bar value={value} />
      {detail && <div className="mt-1.5 text-[11px] text-muted truncate">{detail}</div>}
    </div>
  );
}

const QUICK_ACTIONS: { tab: TabId; label: string; desc: string; icon: IconType }[] = [
  { tab: "workspace", label: "Workspace", desc: "Chat, files, git", icon: FolderCode },
  { tab: "mission", label: "Mission Control", desc: "Every project", icon: Network },
  { tab: "workflows", label: "Workflows", desc: "Multi-agent runs", icon: Workflow },
  { tab: "plans", label: "Plans", desc: "Plan mode output", icon: ClipboardList },
  { tab: "settings", label: "Settings", desc: "Keys & config", icon: SettingsIcon },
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
    <div className="space-y-5">
      {/* Header */}
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold flex items-center gap-2">
            <Sparkles size={22} className="text-brand" /> Asset Studio Light
          </h1>
          <p className="text-sm text-muted mt-0.5">
            Claude Code and Codex · overview
          </p>
        </div>
        <div className="flex items-center gap-2 text-xs">
          {info?.version ? (
            <span className="chip">v{info.version}</span>
          ) : (
            <span className="chip text-muted">v—</span>
          )}
          {info?.keychain_backend && (
            <span className="chip">keychain: {info.keychain_backend}</span>
          )}
        </div>
      </div>

      {/* Headline stats. No money up here: a subscription does not bill per turn, so the
          dollars sit in their own section below that says what they are. */}
      <div className="grid grid-cols-2 lg:grid-cols-3 gap-4">
        <StatCard
          icon={Bot}
          label="Sessions working"
          value={working}
          tone={working > 0 ? "text-brand" : undefined}
          sub={working ? "in a turn right now" : "all quiet"}
        />
        <StatCard
          icon={Users}
          label="Subagents running"
          value={agentsRunning}
          tone={agentsRunning > 0 ? "text-brand" : undefined}
          sub={agentsRunning ? "delegated right now" : "none delegated"}
        />
        <StatCard
          icon={Coins}
          label="Agent turns"
          value={spend ? spend.turns.toLocaleString() : "—"}
          sub={spend ? `across ${spend.projects} project${spend.projects === 1 ? "" : "s"}` : spendErr || "loading"}
        />
      </div>

      {/* The two subscriptions, and what the turns actually went on. The real headline. */}
      <PlanPanel days={14} />

      {/* Cost estimate. Kept, collapsed, and labelled for what it is.

          Every figure in here is a rate card applied to measured tokens. On a subscription none
          of it is charged: it is what the same work would have cost through the API, which is
          useful for comparing one model against another and misleading as a bill. It opens
          closed for that reason, and the cap inside it still works — a user on API keys wants
          it, and a user on a plan should not be shown a total they do not owe. See CostPanel.tsx
          for what the detail covers. */}
      <div className="card p-0 overflow-hidden">
        <button className="w-full flex items-center gap-2 p-4 text-left" onClick={() => setCostOpen(!costOpen)}>
          {costOpen ? <ChevronDown size={16} className="text-muted" /> : <ChevronRight size={16} className="text-muted" />}
          <Coins size={16} className="text-muted" />
          <span className="font-semibold">Cost estimate</span>
          <span className="text-xs text-muted hidden sm:inline">
            list price of the work · not billed on a subscription
          </span>
          <span className="ml-auto flex items-center gap-2 text-xs">
            {spend ? <span className="chip">agents {fmtCost(spend.total)}</span>
                   : spendErr ? <span className="chip text-muted">{spendErr}</span> : null}
            {spend?.cap?.over ? <span className="chip text-warn border-warn/40">over cap</span> : null}
          </span>
        </button>
        {costOpen && (
          <div className="px-4 pb-4">
            <CostPanel spend={spend} />
          </div>
        )}
      </div>

      {/* Machine */}
      <Section
        title="Machine"
        desc="Live resource usage"
        right={
          stats ? (
            <span className="chip">{stats.cpu_cores} cores</span>
          ) : (
            <span className="chip text-muted">no telemetry</span>
          )
        }
      >
        {!stats ? (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {["CPU", "Memory"].map((t) => (
              <div key={t} className="card p-4">
                <div className="flex items-center justify-between text-sm">
                  <span className="font-medium">{t}</span>
                  <span className="text-muted">—</span>
                </div>
                <div className="mt-2">
                  <Bar value={0} />
                </div>
              </div>
            ))}
          </div>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <MachineCard
              icon={Cpu}
              title="CPU"
              primary={`${Math.round(stats.cpu_percent)}%`}
              value={stats.cpu_percent / 100}
              detail={`${stats.cpu_cores} cores`}
            />
            <MachineCard
              icon={MemoryStick}
              title="Memory"
              primary={`${Math.round(stats.ram_percent)}%`}
              value={stats.ram_percent / 100}
              detail={`${stats.ram_used_gb.toFixed(1)} / ${stats.ram_total_gb.toFixed(1)} GB`}
            />
          </div>
        )}
      </Section>

      {/* Quick actions */}
      <Section title="Quick actions" desc="Jump into a workflow">
        <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-3">
          {QUICK_ACTIONS.map(({ tab, label, desc, icon: Icon }) => (
            <button
              key={tab}
              onClick={() => setTab(tab)}
              className="card p-3 text-left hover:border-brand transition-colors group flex flex-col gap-2"
            >
              <span className="rounded-lg bg-panel2 p-2 w-fit text-brand group-hover:text-accent transition-colors">
                <Icon size={18} />
              </span>
              <span className="text-sm font-medium">{label}</span>
              <span className="text-[11px] text-muted">{desc}</span>
            </button>
          ))}
        </div>
      </Section>

      {/* Repositories: branch, ahead / behind, fetch all, pull the ones only behind */}
      <RepoOverview />

    </div>
  );
}
