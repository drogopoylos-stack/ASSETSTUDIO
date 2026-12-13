import { useEffect, useState } from "react";
import { activeJobs, useStore } from "../store/useStore";
import { cls, Meter } from "./ui";

type Work = {
  id: string;
  name: string;
  detail?: string;
  progress?: number | null;
  startedAt?: number;
  endsAt?: number;
  estimatedSeconds?: number;
  queued?: boolean;
  job?: boolean;
};

function duration(seconds: number): string {
  const s = Math.max(0, Math.ceil(seconds));
  if (s < 60) return `${s}s`;
  const minutes = Math.floor(s / 60);
  if (minutes < 60) return `${minutes}m ${s % 60}s`;
  return `${Math.floor(minutes / 60)}h ${minutes % 60}m`;
}

function reading(task: Work | undefined, now: number): string {
  if (!task) return "Idle";
  if (task.queued) return "Queued";
  if (!task.job && task.progress === 1) return "Finishing";
  if (task.endsAt != null && task.endsAt > now) return `~${duration((task.endsAt - now) / 1000)} left`;
  if (task.estimatedSeconds && task.endsAt != null) return `${duration((now - task.endsAt) / 1000)} over estimate`;
  if (task.startedAt != null) return `${duration((now - task.startedAt) / 1000)} elapsed`;
  return "Running";
}

export function JobProgress({ className, cli, showIdle }: {
  className?: string;
  cli?: boolean;
  showIdle?: boolean;
}) {
  const jobs = useStore((s) => s.jobs);
  const liveWork = useStore((s) => s.liveWork);
  const ccLive = useStore((s) => s.ccLive);
  const setTab = useStore((s) => s.setTab);
  const [now, setNow] = useState(Date.now);
  const [expanded, setExpanded] = useState(false);

  const work: Work[] = activeJobs(jobs).map((job) => {
    const queued = job.status === "queued";
    return {
      id: job.id, name: job.label?.trim() || job.provider_id || job.stage || "Job",
      detail: job.step, job: true, queued,
      progress: job.progress_known === false || queued ? null : job.progress,
      startedAt: typeof (job.started_at ?? job.created_at) === "number"
        ? (job.started_at ?? job.created_at) * 1000 : undefined,
      endsAt: job.eta_seconds != null && job.eta_updated_at != null
        ? (job.eta_seconds + job.eta_updated_at) * 1000 : undefined,
    };
  });

  for (const id of new Set([...Object.keys(liveWork.work), ...Object.keys(ccLive)])) {
    const snapshot = liveWork.work[id];
    const event = ccLive[id];
    const current = event && event.at > liveWork.requestedAt ? event : undefined;
    const snapshotCommand = snapshot?.command ?? (snapshot && "progress" in snapshot ? snapshot : null);
    const state = current ? current.state.command : snapshotCommand;
    if (!state || typeof state.elapsed !== "number") continue;
    const at = current?.at ?? liveWork.receivedAt;
    const startedAt = at - state.elapsed * 1000;
    const estimatedSeconds = state.estimated_seconds > 0 ? state.estimated_seconds : undefined;
    const endsAt = estimatedSeconds ? startedAt + estimatedSeconds * 1000
      : state.eta_seconds > 0 ? at + state.eta_seconds * 1000 : undefined;
    const agent = snapshot?.agent || (id.includes("--") && !/^[a-z]--/i.test(id) ? id.split("--")[0] : "claude");
    work.push({
      id, name: agent, detail: state.activity, progress: state.progress, startedAt, endsAt, estimatedSeconds,
    });
  }

  // Keep the most informative running task on the row; queued work is available in the list.
  work.sort((a, b) => Number(!!a.queued) - Number(!!b.queued) ||
    Number(b.progress != null) - Number(a.progress != null) ||
    Number(!!b.job) - Number(!!a.job));
  const task = work[0];
  const active = work.some((item) => !item.queued);
  const multiple = work.length > 1;
  useEffect(() => {
    if (!active) return;
    setNow(Date.now());
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [active]);
  useEffect(() => {
    if (!multiple) setExpanded(false);
  }, [multiple]);

  if (!task && !showIdle) return null;

  const description = task ? [task.name, task.detail, reading(task, now)].filter(Boolean).join(" · ") : "No active work";
  const content = <><ProgressReading task={task} now={now} cli={cli} />
    {multiple && <span className="text-muted">+{work.length - 1}</span>}</>;
  const meterClass = "inline-flex max-w-full items-center gap-2 whitespace-nowrap rounded px-1.5 py-0.5";
  return (
    <div className={cls("relative min-w-0 max-w-full", className)}
      onBlur={(e) => { if (!e.currentTarget.contains(e.relatedTarget)) setExpanded(false); }}
      onKeyDown={(e) => { if (e.key === "Escape") setExpanded(false); }}>
      {multiple || task?.job ? (
        <button type="button" className={cls(meterClass, "hover:bg-panel2")} title={description}
          aria-label={multiple ? `${description}. View ${work.length} active tasks` : `${description}. Open Jobs`}
          aria-expanded={multiple ? expanded : undefined}
          onClick={() => multiple ? setExpanded(!expanded) : setTab("jobs")}>
          {content}
        </button>
      ) : (
        <span className={meterClass} title={description}>{content}</span>
      )}
      {multiple && expanded && (
        <ul className="absolute right-0 top-full z-50 mt-1 max-h-60 w-72 max-w-[90vw] overflow-auto rounded-md border border-line bg-panel p-1.5 shadow-card">
          {work.map((item) => (
            <li key={item.id} className="flex items-center justify-between gap-2 px-1.5 py-1" title={item.detail}>
              <span className="min-w-0 truncate text-text">
                {item.name}
                {item.detail && <span className="ml-1 text-muted">· {item.detail}</span>}
              </span>
              <span className="flex shrink-0 items-center gap-2"><ProgressReading task={item} now={now} cli={cli} /></span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function ProgressReading({ task, now, cli }: { task?: Work; now: number; cli?: boolean }) {
  const estimate = task?.estimatedSeconds && task.startedAt != null && task.progress == null
    ? Math.min(0.95, (now - task.startedAt) / (task.estimatedSeconds * 1000)) : null;
  const progress = task?.progress ?? estimate;
  const pct = typeof progress === "number" && Number.isFinite(progress)
    ? Math.max(0, Math.min(task?.job ? 100 : 99, Math.round(progress * 100))) : null;
  const indeterminate = !!task && !task.queued && pct == null;
  return (
    <>
      {cli && !indeterminate ? (
        <Meter pct={pct ?? 0} className="shrink-0" />
      ) : (
        <span className="block h-2.5 w-16 shrink-0 overflow-hidden rounded-sm bg-panel2" aria-hidden="true">
          <span className={cls("block h-full bg-brand transition-[width]",
            indeterminate && "mx-auto w-1/3 opacity-60 motion-safe:animate-pulse")}
            style={indeterminate ? undefined : { width: `${pct ?? 0}%` }} />
        </span>
      )}
      {pct != null && <span className="font-mono tabular-nums text-text">{estimate != null ? "~" : ""}{pct}%</span>}
      <span className="whitespace-nowrap tabular-nums text-muted">{reading(task, now)}</span>
    </>
  );
}
