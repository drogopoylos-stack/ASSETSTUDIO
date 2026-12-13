import { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  ArrowRight,
  Boxes,
  ChevronDown,
  ChevronRight,
  Bot,
  Coins,
  GitCompareArrows,
  Image as ImageIcon,
  Images,
  KeyRound,
  Layers,
  Loader2,
  Package,
  RefreshCw,
  Settings as SettingsIcon,
  ShieldCheck,
  Sparkles,
  Workflow,
  Zap,
  Cpu,
  MemoryStick,
  Monitor,
} from "lucide-react";
import { api } from "../api/client";
import { useStore } from "../store/useStore";
import type { TabId } from "../store/useStore";
import type { Asset, ProviderInfo, StageType } from "../types";
import { STAGES } from "../types";
import AssetCard from "../components/AssetCard";
import CostPanel from "../components/CostPanel";
import PlanPanel from "../components/PlanPanel";
import RunningNow from "../components/RunningNow";
import RepoOverview from "../components/RepoOverview";
import { Bar, Spinner, cls, fmtCost, pollWhileVisible, useSticky } from "../components/ui";

interface Summary {
  total_assets: number;
  total_cost: number;
  non_commercial_assets: number;
  jobs_running: number;
  by_stage?: Record<string, number>;
}

interface SysInfo {
  version?: string;
  keychain_backend?: string;
  provider_load_errors?: Record<string, string>;
}

type IconType = typeof Package;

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
  alert,
  live,
}: {
  icon: IconType;
  label: string;
  value: React.ReactNode;
  sub?: string;
  tone?: "brand" | "accent" | "ok" | "warn" | "muted";
  alert?: boolean;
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
    <div className={cls("card relative overflow-hidden p-4", alert && "border-warn/50")}>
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

/** One gauge of the machine block: CPU, memory or the GPU. */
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
  { tab: "studio2d", label: "2D Studio", desc: "Text → image", icon: ImageIcon, tone: "text-brand bg-brand/10" },
  { tab: "studio3d", label: "3D Studio", desc: "Image → mesh", icon: Boxes, tone: "text-accent bg-accent/10" },
  { tab: "pipeline", label: "Pipeline", desc: "Chain stages", icon: Workflow, tone: "text-ok bg-ok/10" },
  { tab: "compare", label: "Compare", desc: "Provider A/B", icon: GitCompareArrows, tone: "text-warn bg-warn/10" },
  { tab: "catalog", label: "Catalog", desc: "Browse assets", icon: Layers, tone: "text-brand bg-brand/10" },
  { tab: "settings", label: "Settings", desc: "Keys & config", icon: SettingsIcon, tone: "text-muted bg-panel2" },
];

export default function Dashboard() {
  const setTab = useStore((s) => s.setTab);
  const stats = useStore((s) => s.stats);
  const recentLen = useStore((s) => s.recentAssets.length);
  const toast = useStore((s) => s.toast);

  const [summary, setSummary] = useState<Summary | null>(null);
  // Agent spend and live fan-out. Polled beside the catalog summary rather than in it: the two
  // live in different stores and one must never wait on the other.
  const [spend, setSpend] = useState<Awaited<ReturnType<typeof api.agentSpend>> | null>(null);
  const [agentsRunning, setAgentsRunning] = useState(0);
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
      api.liveStatus().then((r) => setAgentsRunning(r.running_agents_total || 0)).catch(() => {}),
    ]);
    return pollWhileVisible(tick, 10000);
  }, []);
  const [info, setInfo] = useState<SysInfo | null>(null);
  const [providers, setProviders] = useState<ProviderInfo[] | null>(null);
  const [recent, setRecent] = useState<Asset[]>([]);
  const [loading, setLoading] = useState(true);
  const [errorsOpen, setErrorsOpen] = useState(true);
  // Closed by default: those dollars are an estimate of a bill nobody sends.
  const [costOpen, setCostOpen] = useSticky("dash.cost", false);

  // System info + providers load once.
  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const [inf, provs] = await Promise.all([api.systemInfo(), api.providers()]);
        if (!alive) return;
        setInfo(inf);
        setProviders(provs);
      } catch (e: any) {
        useStore.getState().toast(`Failed to load system info: ${e.message}`, "danger");
      }
    })();
    return () => {
      alive = false;
    };
  }, []);

  // Summary + recent assets refetch whenever a new asset streams in.
  const refresh = () => Promise.all([api.catalogSummary(), api.assets({ limit: 12 })])
    .then(([sum, assets]) => { setSummary(sum); setRecent(assets); });
  useEffect(() => {
    let alive = true;
    Promise.all([api.catalogSummary(), api.assets({ limit: 12 })])
      .then(([sum, assets]) => { if (alive) { setSummary(sum); setRecent(assets); } })
      .catch((e) => { if (alive) toast(`Failed to load overview: ${e.message}`, "danger"); })
      .finally(() => { if (alive) setLoading(false); });
    return () => {
      alive = false;
    };
  }, [recentLen, toast]);

  const providersByStage = useMemo(() => {
    const map = new Map<StageType, { total: number; available: number }>();
    for (const { id } of STAGES) map.set(id, { total: 0, available: 0 });
    for (const p of providers || []) {
      const e = map.get(p.stage) || { total: 0, available: 0 };
      e.total += 1;
      if (p.available) e.available += 1;
      map.set(p.stage, e);
    }
    return map;
  }, [providers]);

  const loadErrors = info?.provider_load_errors || {};
  const loadErrorKeys = Object.keys(loadErrors);
  const nonCommercial = summary?.non_commercial_assets ?? 0;
  const ready = providers ? providers.filter((p) => p.available).length : 0;
  const running = agentsRunning || (summary?.jobs_running ?? 0);
  const gpu = stats?.gpus?.[0];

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
            <h1 className="text-2xl font-semibold tracking-tight">Asset Studio</h1>
            <p className="text-sm text-muted">Local-first game-asset generator · overview</p>
          </div>
          <div className="ml-auto flex flex-wrap items-center gap-2 text-xs">
            {running > 0 && (
              <span className="chip text-brand border-brand/40 bg-brand/10">
                <Loader2 size={11} className="animate-spin" />
                {agentsRunning ? `${agentsRunning} agent${agentsRunning === 1 ? "" : "s"} working` : `${running} job${running === 1 ? "" : "s"} running`}
              </span>
            )}
            <span className="chip"><Zap size={11} /> {providers ? `${ready}/${providers.length} providers ready` : "providers…"}</span>
            {info?.keychain_backend && <span className="chip"><KeyRound size={11} /> {info.keychain_backend}</span>}
            <span className={cls("chip font-mono", !info?.version && "text-muted")}>v{info?.version || "—"}</span>
          </div>
        </div>
      </div>

      {/* Headline numbers. No money here: on a subscription nobody is billed for it. The dollars
          are still computed and sit in "Cost estimate" below. */}
      <div className="grid grid-cols-2 lg:grid-cols-3 gap-4">
        <Stat
          icon={Package}
          label="Total assets"
          tone="muted"
          value={loading && !summary ? <Spinner size={20} /> : (summary?.total_assets ?? 0).toLocaleString()}
          sub="images & meshes in the catalog"
        />
        <Stat
          icon={Loader2}
          label={agentsRunning ? "Agents running" : "Jobs running"}
          tone={running > 0 ? "brand" : "muted"}
          value={running}
          live={running > 0}
          sub={agentsRunning ? "delegated right now" : running ? "in the queue" : "nothing in flight"}
        />
        <Stat
          icon={nonCommercial > 0 ? AlertTriangle : ShieldCheck}
          label="Non-commercial assets"
          tone={nonCommercial > 0 ? "warn" : "ok"}
          alert={nonCommercial > 0}
          value={nonCommercial.toLocaleString()}
          sub={nonCommercial > 0 ? "review before shipping" : "all clear to ship"}
        />
      </div>

      {/* Adapter load errors: above the fold when there are any, they block work. */}
      {loadErrorKeys.length > 0 && (
        <div className="card border-warn/50 bg-warn/5 p-0 overflow-hidden">
          <button
            className="w-full flex items-center gap-2 p-4 text-left"
            onClick={() => setErrorsOpen((o) => !o)}
          >
            {errorsOpen ? <ChevronDown size={16} className="text-warn" /> : <ChevronRight size={16} className="text-warn" />}
            <AlertTriangle size={16} className="text-warn" />
            <span className="font-semibold text-warn">
              {loadErrorKeys.length} adapter{loadErrorKeys.length > 1 ? "s" : ""} with load errors
            </span>
            <span className="ml-auto text-xs text-muted">these providers are unavailable</span>
          </button>
          {errorsOpen && (
            <div className="px-4 pb-4 grid gap-2 md:grid-cols-2">
              {loadErrorKeys.map((k) => (
                <div key={k} className="rounded-lg bg-panel2 border border-line p-2.5">
                  <div className="text-xs font-mono font-medium text-warn">{k}</div>
                  <div className="text-[11px] text-muted font-mono mt-1 break-words whitespace-pre-wrap">{loadErrors[k]}</div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* The subscriptions, and what the turns went on. */}
      <PlanPanel days={14} />

      {/* What runs and the repositories beside quick actions and provider readiness */}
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
              <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                <MachineCard icon={Cpu} title="CPU" primary={`${Math.round(stats.cpu_percent)}%`}
                  value={stats.cpu_percent / 100} detail={`${stats.cpu_cores} cores`} />
                <MachineCard icon={MemoryStick} title="Memory" primary={`${Math.round(stats.ram_percent)}%`}
                  value={stats.ram_percent / 100}
                  detail={`${stats.ram_used_gb.toFixed(1)} / ${stats.ram_total_gb.toFixed(1)} GB`} />
                {gpu ? (
                  <MachineCard icon={Monitor} title={gpu.name} primary={`${Math.round(gpu.util_percent)}%`}
                    value={gpu.util_percent / 100}
                    detail={`VRAM ${(gpu.vram_used_mb / 1024).toFixed(1)} / ${(gpu.vram_total_mb / 1024).toFixed(1)} GB${
                      gpu.temperature_c != null ? ` · ${Math.round(gpu.temperature_c)}°C` : ""}`} />
                ) : (
                  <MachineCard icon={Monitor} title="GPU" primary="none" value={0} detail="Running on CPU only" />
                )}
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
                {summary?.total_cost ? <span className="chip">assets {money(summary.total_cost)}</span> : null}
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

          <Block
            title="Provider readiness"
            desc="Available adapters per stage"
            right={providers ? (
              <span className="chip"><Zap size={11} /> {ready}/{providers.length} ready</span>
            ) : <Spinner />}
          >
            {!providers ? (
              <div className="py-6 flex justify-center"><Spinner size={20} /></div>
            ) : (
              <div className="space-y-2">
                {STAGES.map((s) => {
                  const e = providersByStage.get(s.id) || { total: 0, available: 0 };
                  const share = e.total ? e.available / e.total : 0;
                  const tone = e.total === 0 ? "bg-line" : share === 1 ? "bg-ok" : share > 0 ? "bg-warn" : "bg-danger";
                  const text = e.total === 0 ? "text-muted/60" : share === 1 ? "text-ok" : share > 0 ? "text-warn" : "text-danger";
                  return (
                    <div key={s.id} className={cls("flex items-center gap-3", e.total === 0 && "opacity-50")}
                      title={`${s.label}: ${e.available} of ${e.total} adapters available`}>
                      <span className="w-24 shrink-0 text-xs truncate">{s.label}</span>
                      <div className="h-1.5 flex-1 rounded-full bg-panel2 overflow-hidden">
                        <div className={cls("h-full rounded-full transition-all", tone)} style={{ width: `${Math.max(e.total ? 6 : 0, share * 100)}%` }} />
                      </div>
                      <span className={cls("w-10 shrink-0 text-right text-[11px] font-mono tabular-nums", text)}>
                        {e.available}/{e.total}
                      </span>
                    </div>
                  );
                })}
              </div>
            )}
          </Block>
        </div>
      </div>

      {/* Recent assets */}
      <Block
        title="Recent assets"
        desc="Newest generations across all stages"
        right={
          <div className="flex items-center gap-1">
            <button
              className="btn-ghost text-xs"
              title="Refresh"
              onClick={() => {
                setLoading(true);
                refresh().catch((e) => toast(`Refresh failed: ${e.message}`, "danger")).finally(() => setLoading(false));
              }}
            >
              <RefreshCw size={13} className={cls(loading && "animate-spin")} /> Refresh
            </button>
            <button className="btn-ghost text-xs" onClick={() => setTab("catalog")}>
              Open Catalog <ArrowRight size={13} />
            </button>
          </div>
        }
      >
        {recent.length === 0 ? (
          <div className="flex flex-col items-center justify-center gap-3 py-10 text-muted">
            <span className="rounded-2xl bg-panel2 p-3"><Images size={22} /></span>
            <span className="text-sm">{loading ? "Loading…" : "No assets yet — generate your first one from the 2D Studio"}</span>
            {!loading && (
              <button className="btn-primary text-xs" onClick={() => setTab("studio2d")}>
                <ImageIcon size={13} /> Open the 2D Studio
              </button>
            )}
          </div>
        ) : (
          <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6 gap-3">
            {recent.map((a) => (
              <AssetCard key={a.id} asset={a} compact onClick={() => setTab("catalog")} />
            ))}
          </div>
        )}
      </Block>
    </div>
  );
}
