import { useEffect, useState } from "react";
import { ChevronDown, Loader2, Music, Video, Image as ImageIcon, Box, AlertTriangle } from "lucide-react";
import { activeJobs, useStore } from "../store/useStore";
import { cls } from "./ui";
import type { Job } from "../types";

/** Live progress for everything the Studio is generating right now.
 *
 *  One row per active job: a bar, the percentage, the step name and the ETA. Clicking
 *  expands a list so several jobs can be watched at once. It renders nothing at all
 *  when the machine is idle, so the bar stays quiet.
 *
 *  Jobs run by the local models (ComfyUI video and music) arrive through the same job
 *  websocket as every other provider, so they appear here without extra wiring. */

const ICON: Record<string, typeof Video> = {
  image2d: ImageIcon,
  video2d: Video,
  process2d: ImageIcon,
  gen3d: Box,
  texture: Box,
  rig: Box,
  optimize: Box,
  qa: Box,
};

function mmss(s: number | null | undefined): string {
  if (!s || s < 0) return "";
  const m = Math.floor(s / 60);
  const r = Math.round(s % 60);
  return m > 0 ? `${m}m ${r}s` : `${r}s`;
}

function Row({ job, z }: { job: Job; z: { text: string; meter: string; icon: number } }) {
  const Icon = ICON[job.stage] || Music;
  const pct = Math.round((job.progress ?? 0) * 100);
  const eta = mmss(job.eta_seconds ?? null);
  const label = job.label || job.provider_id || job.stage;
  return (
    <div className="flex items-center gap-2 min-w-0" title={`${label} — ${job.step || "working"}`}>
      <Icon size={z.icon - 2} className="shrink-0 text-brand" />
      <span className="truncate max-w-[9rem]">{label}</span>
      <span className={cls("relative overflow-hidden rounded bg-panel2 shrink-0", z.meter)}>
        <span className="absolute inset-y-0 left-0 bg-brand transition-[width] duration-500"
          style={{ width: `${Math.max(2, Math.min(100, pct))}%` }} />
      </span>
      <span className="tabular-nums shrink-0">{pct}%</span>
      {eta && <span className="text-muted shrink-0">eta {eta}</span>}
    </div>
  );
}

export function JobsPill({
  compact,
  meter,
  text,
  icon,
}: {
  compact?: boolean;
  meter: string;
  text: string;
  icon: number;
}) {
  const jobs = useStore((s) => s.jobs);
  const setTab = useStore((s) => s.setTab);
  const [open, setOpen] = useState(false);
  const all = Object.values(jobs);
  const active = activeJobs(jobs);
  const z = { text, meter, icon };

  // a tick so the ETA counts down between websocket updates
  const [, setNow] = useState(0);
  useEffect(() => {
    if (!active.length) return;
    const t = setInterval(() => setNow((n) => n + 1), 1000);
    return () => clearInterval(t);
  }, [active.length]);

  if (!active.length) return null;

  const failed = all.filter((j) => j.status === "failed");
  const first = active[0];

  return (
    <span className="relative flex items-center gap-1">
      <button onClick={() => setOpen((v) => !v)}
        className="flex items-center gap-1.5 rounded px-1.5 py-0.5 hover:bg-panel2"
        title={`${active.length} generation${active.length > 1 ? "s" : ""} running — click for the list`}>
        <Loader2 size={icon - 3} className="animate-spin text-brand shrink-0" />
        {compact
          ? <span className="tabular-nums text-brand">{Math.round((first.progress ?? 0) * 100)}%</span>
          : <Row job={first} z={z} />}
        {active.length > 1 && <span className="text-brand">+{active.length - 1}</span>}
        <ChevronDown size={icon - 4} className={cls("transition", open && "rotate-180")} />
      </button>
      {failed.length > 0 && (
        <button onClick={() => setTab("jobs")} title={`${failed.length} failed job(s)`}
          className="text-danger hover:opacity-80">
          <AlertTriangle size={icon - 3} />
        </button>
      )}
      {open && (
        <div className="absolute bottom-full right-0 mb-2 w-[22rem] rounded border border-line bg-panel shadow-lg p-2 space-y-1.5 z-50">
          {active.map((j) => (
            <button key={j.id} onClick={() => { setTab("jobs"); setOpen(false); }}
              className="w-full text-left rounded px-1.5 py-1 hover:bg-panel2">
              <Row job={j} z={z} />
              {j.step && <div className="pl-6 text-[10px] text-muted truncate">{j.step}</div>}
            </button>
          ))}
        </div>
      )}
    </span>
  );
}
