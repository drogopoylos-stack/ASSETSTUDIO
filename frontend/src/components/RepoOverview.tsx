import { useEffect, useMemo, useState } from "react";
import { ArrowDown, ArrowUp, Check, CloudDownload, GitBranch, Loader2, RefreshCw } from "lucide-react";
import { api } from "../api/client";
import { useStore } from "../store/useStore";
import type { GitRepoRow } from "../types";
import { GitPanel } from "./GitPanel";
import { cls, pollWhileVisible, timeAgo } from "./ui";

/** Every open workspace that is a git repository, on the Dashboard: which branch, how far from
 *  its remote, how much is uncommitted. "Fetch all" asks every remote at once, so "behind" is
 *  true now; "Pull" fast-forwards the ones that are only behind. A row opens the full git panel.
 *
 *  WHY (2026-11-22): the rail showed a branch name and a dot, and "behind" was counted against
 *  whatever the last pull had fetched. kappow said 0 behind while origin had 42 new commits. */

type Show = "all" | "behind" | "changes";

export default function RepoOverview() {
  const toast = useStore((s) => s.toast);
  const [rows, setRows] = useState<GitRepoRow[] | null>(null);
  const [err, setErr] = useState("");
  const [fetching, setFetching] = useState(false);
  const [pulling, setPulling] = useState(false);
  const [armPull, setArmPull] = useState(false);
  const [show, setShow] = useState<Show>("all");
  const [open, setOpen] = useState<GitRepoRow | null>(null);

  const load = (fetch = false) => api.gitOverview(fetch)
    .then((r) => { setRows(r.repos); setErr(""); return r; })
    .catch((e) => { setErr(/404/.test(e?.message || "") ? "Restart the backend to show the repositories." : "Not available."); return null; });
  useEffect(() => pollWhileVisible(() => load(false), 60000), []);
  useEffect(() => {
    if (!armPull) return;
    const t = window.setTimeout(() => setArmPull(false), 4000);
    return () => window.clearTimeout(t);
  }, [armPull]);

  async function fetchAll() {
    setFetching(true);
    const r = await load(true);
    setFetching(false);
    if (r) toast(`Fetched ${r.fetched} repositories${r.fetch_errors ? ` · ${r.fetch_errors} failed` : ""}`, r.fetch_errors ? "danger" : "ok");
  }

  const all = rows || [];
  const pullable = all.filter((r) => r.behind > 0 && r.ahead === 0 && r.upstream && !r.conflicts);
  const behind = all.filter((r) => r.behind > 0).length;
  const dirty = all.filter((r) => r.changed > 0).length;

  async function pullAll() {
    setArmPull(false);
    setPulling(true);
    const r = await api.gitPullAll(pullable.map((x) => x.path)).catch((e) => ({ ok: false, pulled: 0, refused: 0, results: [], error: e.message } as any));
    setPulling(false);
    if (r.pulled) toast(`Pulled ${r.pulled} repositor${r.pulled === 1 ? "y" : "ies"}`, "ok");
    for (const x of (r.results || []).filter((y: any) => !y.ok)) {
      toast(`${x.path.split(/[\\/]/).pop()}: ${x.error}`, "danger");
    }
    load(false);
  }

  const list = useMemo(() => all.filter((r) =>
    show === "all" ? true : show === "behind" ? r.behind > 0 : r.changed > 0), [all, show]);

  return (
    <div className="card overflow-hidden">
      <div className="flex flex-wrap items-center gap-3 px-4 py-3 border-b border-line bg-gradient-to-r from-panel2/70 to-transparent">
        <span className="rounded-lg bg-accent/10 text-accent p-2"><GitBranch size={18} /></span>
        <div className="min-w-0">
          <div className="font-semibold leading-tight">Repositories</div>
          <div className="text-[11px] text-muted">
            {rows === null ? (err || "Reading the workspaces…")
              : `${all.length} in your workspaces · ${behind} behind · ${dirty} with uncommitted changes`}
          </div>
        </div>
        <div className="ml-auto flex flex-wrap items-center gap-1.5">
          {pullable.length > 0 && (
            <button className={cls("btn text-xs py-1 px-2.5", armPull ? "bg-warn/20 border-warn/50 text-warn" : "hover:border-warn/40")}
              disabled={pulling}
              title={`Fast-forward ${pullable.map((p) => p.name).join(", ")}. git refuses, and changes nothing, where an incoming commit touches a file you changed.`}
              onClick={() => (armPull ? pullAll() : setArmPull(true))}>
              {pulling ? <Loader2 size={12} className="animate-spin" /> : <ArrowDown size={12} />}
              {armPull ? `Click again to pull ${pullable.length}` : `Pull ${pullable.length} behind`}
            </button>
          )}
          <button className="btn text-xs py-1 px-2.5" disabled={fetching} onClick={fetchAll}
            title="Ask every remote what it has. Changes no file and no branch.">
            {fetching ? <Loader2 size={12} className="animate-spin" /> : <CloudDownload size={12} />} Fetch all
          </button>
          <div className="flex rounded-lg border border-line bg-panel2 p-0.5 text-[11px]">
            {([["all", "All"], ["behind", "Behind"], ["changes", "Changes"]] as [Show, string][]).map(([id, l]) => (
              <button key={id} onClick={() => setShow(id)}
                className={cls("px-2 py-0.5 rounded-md", show === id ? "bg-panel text-text shadow" : "text-muted hover:text-text")}>
                {l}
              </button>
            ))}
          </div>
          <button className="btn-ghost text-xs p-1.5" title="Refresh" onClick={() => load(false)}><RefreshCw size={13} /></button>
        </div>
      </div>

      {rows === null ? (
        <div className="p-6 text-center text-sm text-muted">{err || "…"}</div>
      ) : list.length === 0 ? (
        <div className="p-6 text-center text-sm text-muted">Nothing to show here.</div>
      ) : (
        <div className="divide-y divide-line/70 max-h-[420px] overflow-y-auto">
          {list.map((r) => (
            <button key={r.path} onClick={() => setOpen(r)}
              className="w-full text-left px-4 py-2 flex items-center gap-3 hover:bg-panel2/50 transition-colors">
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2 min-w-0">
                  <span className="font-medium truncate">{r.name}</span>
                  <span className="shrink-0 inline-flex items-center gap-1 rounded-md border border-line bg-panel2 px-1.5 py-[1px] font-mono text-[10px] text-muted">
                    <GitBranch size={9} className="text-brand" />{r.branch}
                  </span>
                  {r.workspaces.length > 1 && <span className="text-[10px] text-muted shrink-0">{r.workspaces.length} workspaces</span>}
                </div>
                <div className="text-[11px] text-muted truncate">
                  {r.last ? <>{r.last.subject} · <span className="text-muted/70">{r.last.when}</span></> : "no commits yet"}
                </div>
              </div>
              <div className="shrink-0 flex items-center gap-3 text-[11px] tabular-nums">
                {r.changed > 0 && <span className="text-warn" title="uncommitted changes">{r.changed} changed</span>}
                {r.upstream ? (
                  r.ahead || r.behind ? (
                    <span className="flex items-center gap-1.5">
                      {r.ahead > 0 && <span className="text-brand flex items-center" title="commits to push"><ArrowUp size={11} />{r.ahead}</span>}
                      {r.behind > 0 && <span className="text-warn font-semibold flex items-center" title="commits to pull"><ArrowDown size={11} />{r.behind}</span>}
                    </span>
                  ) : <span className="text-ok/80 flex items-center gap-0.5" title={`same as ${r.upstream}`}><Check size={11} /> synced</span>
                ) : <span className="text-muted/50">{r.remote ? "not published" : "no remote"}</span>}
                <span className={cls("w-20 text-right", r.fetch_error ? "text-danger" : "text-muted/60")}
                  title={r.fetch_error || "the last time this repository asked its remote"}>
                  {r.fetch_error ? "fetch failed" : r.remote ? (r.fetched_at ? timeAgo(r.fetched_at) : "never") : ""}
                </span>
              </div>
            </button>
          ))}
        </div>
      )}

      {open && <GitPanel path={open.path} name={open.name} onClose={() => { setOpen(null); load(false); }} />}
    </div>
  );
}
