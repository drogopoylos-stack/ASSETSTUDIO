import { useCallback, useEffect, useRef, useState } from "react";
import {
  ArrowDown, ArrowUp, Check, CloudDownload, GitBranch, GitCommitHorizontal, Github, History,
  Loader2, Plus, RefreshCw, Tag, X,
} from "lucide-react";
import { api } from "../api/client";
import { cls, timeAgo } from "./ui";
import type { GitBranches, GitHistory, GitStatus } from "../types";

// Source control for one workspace or worktree: what changed, which branch, what the remote has.
//
// Still no rebase, reset, force-push or anything that rewrites history — those are the operations
// where a wrong click costs work, and they belong in a terminal where you can see exactly what you
// are agreeing to. What is here can each be undone or refuses on its own:
//   * Fetch changes no file and no local branch, only what "behind" is counted against. It runs
//     once when the panel opens: before, "behind 0" could be weeks old (kappow was 42 behind and
//     said 0), which is the "correct git" question the panel could not answer.
//   * Pull is fast-forward only. git refuses, and names the files, when an incoming commit would
//     touch a file you changed — so uncommitted work no longer blocks it.
//   * Switch is refused with uncommitted changes; a new branch takes them along.
//   * Push is never forced and is only ever a press of its own button.
const STATE_COLOUR: Record<string, string> = {
  added: "text-ok", untracked: "text-ok",
  modified: "text-warn", changed: "text-warn", renamed: "text-warn", copied: "text-warn",
  deleted: "text-danger", conflict: "text-danger",
};
const STATE_MARK: Record<string, string> = {
  added: "A", untracked: "?", modified: "M", changed: "M",
  renamed: "R", copied: "C", deleted: "D", conflict: "!",
};

type Tab = "changes" | "branches" | "history";
type R = { ok: boolean; error?: string; message?: string };

function RefChip({ r }: { r: string }) {
  const tag = r.startsWith("tag: ");
  const head = r.startsWith("HEAD -> ");
  const text = tag ? r.slice(5) : head ? r.slice(8) : r;
  return (
    <span className={cls("inline-flex items-center gap-0.5 rounded px-1 py-[1px] text-[9px] font-mono border shrink-0",
      tag ? "text-warn border-warn/30 bg-warn/5"
        : head ? "text-brand border-brand/40 bg-brand/10"
        : r.includes("/") ? "text-accent border-accent/30 bg-accent/5" : "text-muted border-line")}>
      {tag && <Tag size={8} />}{text}
    </span>
  );
}

export function GitPanel({ path, name, onClose }: {
  path: string; name: string; onClose: () => void;
}) {
  const [st, setSt] = useState<GitStatus | null>(null);
  const [br, setBr] = useState<GitBranches | null>(null);
  const [hist, setHist] = useState<GitHistory | null>(null);
  const [gh, setGh] = useState<Awaited<ReturnType<typeof api.gitGithub>> | null>(null);
  const [tab, setTab] = useState<Tab>("changes");
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState("");
  const [fetching, setFetching] = useState(false);
  const [fetchedAt, setFetchedAt] = useState(0);
  const [note, setNote] = useState("");
  const [err, setErr] = useState("");
  const [repoName, setRepoName] = useState(name);
  const [priv, setPriv] = useState(true);
  const [newBranch, setNewBranch] = useState("");
  const [filter, setFilter] = useState("");

  const load = useCallback(() => {
    api.gitStatus(path).then(setSt).catch((e) => setErr(String(e?.message || e)));
    api.gitBranches(path).then((b) => { setBr(b); if (b.fetched_at) setFetchedAt(b.fetched_at); }).catch(() => {});
    api.gitHistory(path, 40).then(setHist).catch(() => {});
  }, [path]);

  const doFetch = useCallback(async (quiet: boolean) => {
    setFetching(true);
    if (!quiet) { setErr(""); setNote(""); }
    const r = await api.gitFetch(path).catch((e) => ({ ok: false, error: String(e?.message || e), no_remote: false } as any));
    setFetching(false);
    if (r.ok) {
      if (r.fetched_at) setFetchedAt(r.fetched_at);
      if (!quiet) setNote(r.behind ? `The remote has ${r.behind} new commit(s).` : "Up to date with the remote.");
    } else if (!quiet || !r.no_remote) {
      if (!r.no_remote) setErr(`Fetch: ${r.error}`);
    }
    load();
  }, [path, load]);

  // Status first (instant), then one fetch so "behind" is true now, not as of the last pull.
  const fetchedOnce = useRef(false);
  useEffect(() => { load(); api.gitGithub().then(setGh).catch(() => {}); }, [load]);
  useEffect(() => {
    if (fetchedOnce.current || !st?.is_repo || !st.remote) return;
    fetchedOnce.current = true;
    doFetch(true);
  }, [st, doFetch]);

  async function run(kind: string, fn: () => Promise<R>) {
    setBusy(kind); setErr(""); setNote("");
    const r: R = await fn().catch((e) => ({ ok: false, error: String(e?.message || e) }));
    setBusy("");
    if (!r.ok) { setErr(r.error || `${kind} failed`); return false; }
    setNote(r.message || `${kind} done`);
    load();
    return true;
  }

  const files = st?.files || [];
  const changed = (st?.staged || 0) + (st?.unstaged || 0) + (st?.untracked || 0);
  const label = "text-[11px] font-medium text-muted mb-1 block";
  const local = (br?.local || []).filter((b) => !filter || b.name.toLowerCase().includes(filter.toLowerCase()));
  const remote = (br?.remote || []).filter((b) => !filter || b.name.toLowerCase().includes(filter.toLowerCase()));
  const commit = () => run("commit", () => api.gitCommit({ path, message: msg }) as Promise<R>).then((okd) => okd && setMsg(""));

  const TabBtn = ({ id, children }: { id: Tab; children: React.ReactNode }) => (
    <button onClick={() => setTab(id)}
      className={cls("px-3 py-1.5 text-xs font-medium border-b-2 -mb-px flex items-center gap-1.5 transition-colors",
        tab === id ? "border-brand text-text" : "border-transparent text-muted hover:text-text")}>
      {children}
    </button>
  );

  return (
    <>
      <div className="fixed inset-0 z-[120] bg-black/60" onClick={onClose} />
      <div className="fixed inset-0 z-[121] flex items-center justify-center p-4 pointer-events-none">
        <div className="card w-[48rem] max-w-full h-[82vh] flex flex-col shadow-card pointer-events-auto overflow-hidden"
          onKeyDown={(e) => { if (e.key === "Escape") { e.stopPropagation(); onClose(); } }}>

          {/* Header: the repository, the branch, and where it stands against the remote */}
          <div className="px-4 pt-3 pb-2 shrink-0 bg-gradient-to-r from-panel2/70 to-transparent border-b border-line">
            <div className="flex items-center gap-2">
              <span className="rounded-lg bg-brand/10 text-brand p-1.5"><GitBranch size={15} /></span>
              <span className="text-sm font-semibold truncate">{name}</span>
              {st?.branch && (
                <button onClick={() => setTab("branches")} title="Branches"
                  className="flex items-center gap-1 rounded-md border border-line bg-panel2 px-1.5 py-0.5 font-mono text-[11px] hover:border-brand/60">
                  <GitBranch size={10} className="text-brand" />{st.branch}
                </button>
              )}
              {st?.is_repo && st.upstream && (
                <span className="flex items-center gap-2 text-[11px] ml-1">
                  <span className={cls("flex items-center gap-0.5", st.ahead ? "text-brand" : "text-muted/50")}
                    title={`${st.ahead} commit(s) here that ${st.upstream} does not have`}><ArrowUp size={11} />{st.ahead}</span>
                  <span className={cls("flex items-center gap-0.5", st.behind ? "text-warn font-semibold" : "text-muted/50")}
                    title={`${st.behind} commit(s) on ${st.upstream} that are not here`}><ArrowDown size={11} />{st.behind}</span>
                </span>
              )}
              <div className="ml-auto flex items-center gap-1">
                {st?.remote && (
                  <span className="text-[10px] text-muted/70 mr-1" title="The last time this repository asked its remote what it has">
                    {fetching ? "checking the remote…" : fetchedAt ? `fetched ${timeAgo(fetchedAt)}` : "never fetched"}
                  </span>
                )}
                {st?.remote && (
                  <button className="btn-ghost text-[11px] px-2 py-1" disabled={fetching} onClick={() => doFetch(false)}
                    title="Ask the remote what it has. Changes no file.">
                    {fetching ? <Loader2 size={12} className="animate-spin" /> : <CloudDownload size={12} />} Fetch
                  </button>
                )}
                <button className="text-muted hover:text-text p-1" title="Refresh" onClick={load}><RefreshCw size={13} /></button>
                <button className="text-muted hover:text-text p-1" onClick={onClose}><X size={15} /></button>
              </div>
            </div>
            <div className="flex items-center gap-2 mt-1 text-[10px] text-muted/70 min-w-0">
              <span className="font-mono truncate" title={path}>{path}</span>
              {st?.upstream && <span className="font-mono shrink-0">→ {st.upstream}</span>}
              {st?.host && <span className="shrink-0">· {st.host}</span>}
            </div>
          </div>

          {!st ? <div className="text-xs text-muted p-6">reading the repository…</div>
            : !st.is_repo ? (
              <div className="text-xs text-muted p-6 leading-snug">
                {st.error || "This folder is not a git repository."}
                <div className="mt-1 text-muted/70">Run <span className="font-mono">git init</span> in it first.</div>
              </div>
            ) : (
              <>
                {/* Pull call-out: the remote has news */}
                {(st.behind || 0) > 0 && (
                  <div className="mx-4 mt-3 shrink-0 flex items-center gap-3 rounded-lg border border-warn/40 bg-warn/5 px-3 py-2">
                    <ArrowDown size={14} className="text-warn shrink-0" />
                    <div className="text-xs min-w-0">
                      <span className="text-warn font-medium">{st.upstream} has {st.behind} commit{st.behind === 1 ? "" : "s"} you do not have.</span>
                      {(st.ahead || 0) > 0 && <span className="text-muted"> You also have {st.ahead} of your own, so a fast-forward is not possible.</span>}
                    </div>
                    <button className="btn text-xs ml-auto shrink-0" disabled={!!busy || (st.ahead || 0) > 0}
                      onClick={() => setTab("history")}>See them</button>
                    <button className="btn-primary text-xs shrink-0" disabled={!!busy || (st.ahead || 0) > 0}
                      title="Fast-forward only. git refuses, and changes nothing, if an incoming commit touches a file you changed."
                      onClick={() => run("pull", () => api.gitPull(path))}>
                      {busy === "pull" ? <Loader2 size={13} className="animate-spin" /> : <ArrowDown size={13} />} Pull {st.behind}
                    </button>
                  </div>
                )}

                <div className="flex items-center gap-1 px-4 mt-2 border-b border-line shrink-0">
                  <TabBtn id="changes">
                    <GitCommitHorizontal size={12} /> Changes
                    {changed > 0 && <span className="rounded-full bg-warn/15 text-warn px-1.5 text-[10px]">{changed}</span>}
                  </TabBtn>
                  <TabBtn id="branches">
                    <GitBranch size={12} /> Branches
                    {br && <span className="rounded-full bg-panel2 text-muted px-1.5 text-[10px]">{br.local.length + br.remote.length}</span>}
                  </TabBtn>
                  <TabBtn id="history">
                    <History size={12} /> History
                    {!!hist?.incoming.length && <span className="rounded-full bg-warn/15 text-warn px-1.5 text-[10px]">↓{st.behind || hist.incoming.length}</span>}
                  </TabBtn>
                </div>

                <div className="flex-1 min-h-0 overflow-auto px-4 py-3">
                  {tab === "changes" && (
                    <>
                      {st.unborn && <div className="text-[11px] text-muted mb-2">No commits yet — this will be the first.</div>}
                      {st.identity && !st.identity.ok && (
                        <div className="text-[11px] text-warn mb-2 leading-snug">
                          git does not know who you are yet, so it cannot record a commit. Set it once:
                          <div className="font-mono text-[10px] text-muted mt-1">
                            git config --global user.name "Your Name"<br />
                            git config --global user.email "you@example.com"
                          </div>
                        </div>
                      )}
                      {!!st.conflicts && (
                        <div className="text-[11px] text-danger mb-2">{st.conflicts} file(s) have merge conflicts — resolve them before committing.</div>
                      )}
                      <div className="rounded-lg border border-line/70 overflow-hidden">
                        {st.clean ? (
                          <div className="text-xs text-muted p-4 flex items-center gap-2">
                            <Check size={14} className="text-ok" /> Nothing has changed since the last commit.
                          </div>
                        ) : (
                          <div className="divide-y divide-line/40">
                            {files.map((f) => (
                              <div key={f.path} className="flex items-center gap-2 px-2.5 py-1 text-[11px] hover:bg-panel2/50">
                                <span className={cls("font-mono w-3 shrink-0 text-center", STATE_COLOUR[f.state] || "text-muted")}
                                  title={f.state}>{STATE_MARK[f.state] || "•"}</span>
                                <span className="font-mono truncate text-text/80" title={f.path}>{f.path}</span>
                                {f.staged && <span className="ml-auto text-[9px] text-ok/70 shrink-0">staged</span>}
                              </div>
                            ))}
                            {!!st.truncated && <div className="px-2 py-1 text-[10px] text-muted/70">…and {st.truncated} more</div>}
                          </div>
                        )}
                      </div>
                      {st.last_commit && (
                        <div className="text-[10px] text-muted/70 mt-2">
                          Last commit: <span className="font-mono">{st.last_commit.hash}</span> {st.last_commit.subject} · {st.last_commit.when} · {st.last_commit.author}
                        </div>
                      )}

                      {/* nowhere to push yet */}
                      {!st.remote && (
                        <div className="mt-4 pt-3 border-t border-line">
                          {!gh?.authenticated ? (
                            <div className="text-[11px] text-muted leading-snug">
                              {gh?.installed
                                ? "The GitHub CLI is installed but not signed in. Run `gh auth login` once."
                                : "Install the GitHub CLI (gh) to create a repository from here."}
                            </div>
                          ) : (
                            <>
                              <label className={label}>Create it on GitHub</label>
                              <div className="flex items-center gap-2">
                                <input className="input text-xs font-mono flex-1" value={repoName}
                                  onChange={(e) => setRepoName(e.target.value)} />
                                <label className="flex items-center gap-1 text-[11px] text-muted cursor-pointer shrink-0">
                                  <input type="checkbox" checked={priv} onChange={(e) => setPriv(e.target.checked)} /> private
                                </label>
                                <button className="btn text-xs shrink-0" disabled={!!busy || !repoName.trim()}
                                  onClick={() => run("create", () => api.gitCreateRepo({
                                    path, name: repoName.trim(), private: priv, push: false }) as Promise<R>)}>
                                  {busy === "create" ? <Loader2 size={13} className="animate-spin" /> : <Github size={13} />}
                                  Create
                                </button>
                              </div>
                              <p className="text-[10px] text-muted/60 mt-1 leading-snug">
                                Creates the repository and wires it up as <span className="font-mono">origin</span>.
                                It does not push — that stays a separate press.
                              </p>
                            </>
                          )}
                        </div>
                      )}
                    </>
                  )}

                  {tab === "branches" && (
                    <>
                      <div className="flex items-center gap-2 mb-3">
                        <input className="input text-xs flex-1" placeholder="Filter branches…" value={filter}
                          onChange={(e) => setFilter(e.target.value)} />
                        <input className="input text-xs font-mono w-48" placeholder="new-branch-name" value={newBranch}
                          onChange={(e) => setNewBranch(e.target.value.replace(/\s+/g, "-"))}
                          onKeyDown={(e) => {
                            if (e.key === "Enter" && newBranch.trim())
                              run("branch", () => api.gitNewBranch(path, newBranch.trim())).then((o) => o && setNewBranch(""));
                          }} />
                        <button className="btn text-xs shrink-0" disabled={!!busy || !newBranch.trim()}
                          title="Make a branch from here and switch to it. Your uncommitted changes come along."
                          onClick={() => run("branch", () => api.gitNewBranch(path, newBranch.trim())).then((o) => o && setNewBranch(""))}>
                          {busy === "branch" ? <Loader2 size={13} className="animate-spin" /> : <Plus size={13} />} New branch
                        </button>
                      </div>

                      {!br ? <div className="text-xs text-muted">reading the branches…</div> : (
                        <>
                          <div className="text-[10px] uppercase tracking-wide text-muted/70 mb-1">On this PC</div>
                          <div className="rounded-lg border border-line/70 divide-y divide-line/40 mb-4">
                            {local.map((b) => {
                              const blocked = !b.current && (!st.clean || !!b.worktree);
                              return (
                                <div key={b.name} className={cls("flex items-center gap-2 px-2.5 py-1.5 text-xs", b.current && "bg-brand/[0.06]")}>
                                  <span className={cls("h-2 w-2 rounded-full shrink-0", b.current ? "bg-brand" : "bg-line")} />
                                  <span className={cls("font-mono truncate", b.current ? "text-brand font-semibold" : "text-text/90")} title={b.name}>{b.name}</span>
                                  {b.upstream ? (
                                    <span className="flex items-center gap-1.5 text-[10px] shrink-0">
                                      {b.gone ? <span className="text-danger" title={`${b.upstream} was deleted on the remote`}>remote gone</span> : (
                                        <>
                                          {b.ahead > 0 && <span className="text-brand flex items-center"><ArrowUp size={10} />{b.ahead}</span>}
                                          {b.behind > 0 && <span className="text-warn flex items-center"><ArrowDown size={10} />{b.behind}</span>}
                                          {!b.ahead && !b.behind && <span className="text-ok/70" title={`same as ${b.upstream}`}>✓ synced</span>}
                                        </>
                                      )}
                                    </span>
                                  ) : <span className="text-[10px] text-muted/50 shrink-0">local only</span>}
                                  {b.worktree && <span className="text-[10px] text-accent shrink-0 truncate max-w-[10rem]" title={`checked out in ${b.worktree}`}>in another worktree</span>}
                                  <span className="text-[10px] text-muted truncate min-w-0 flex-1" title={b.subject}>{b.subject}</span>
                                  <span className="text-[10px] text-muted/70 shrink-0 w-24 text-right">{b.when}</span>
                                  {b.current ? <span className="text-[10px] text-brand w-16 text-right shrink-0">current</span> : (
                                    <button className="btn text-[10px] px-2 py-0.5 w-16 justify-center shrink-0" disabled={!!busy || blocked}
                                      title={b.worktree ? `Open in ${b.worktree}` : !st.clean ? "Commit your changes first" : `Switch to ${b.name}`}
                                      onClick={() => run("switch", () => api.gitSwitch(path, b.name))}>
                                      {busy === "switch" ? <Loader2 size={11} className="animate-spin" /> : "Switch"}
                                    </button>
                                  )}
                                </div>
                              );
                            })}
                            {!local.length && <div className="text-xs text-muted p-2">No branch matches.</div>}
                          </div>

                          {remote.length > 0 && (
                            <>
                              <div className="text-[10px] uppercase tracking-wide text-muted/70 mb-1">On the remote (GitHub)</div>
                              <div className="rounded-lg border border-line/70 divide-y divide-line/40">
                                {remote.map((b) => {
                                  const lname = b.local || b.name.split("/").slice(1).join("/");
                                  const here = (br?.local || []).find((l) => l.name === lname);
                                  const isCur = !!here?.current;
                                  const away = here?.worktree || "";
                                  return (
                                  <div key={b.name} className={cls("flex items-center gap-2 px-2.5 py-1.5 text-xs", isCur && "bg-brand/[0.06]")}>
                                    <span className="h-2 w-2 rounded-full shrink-0 border border-accent/60" />
                                    <span className="font-mono truncate text-accent shrink-0 max-w-[14rem]" title={b.name}>{b.name}</span>
                                    {!!b.tracked_by?.length && (
                                      <span className="text-[10px] text-muted/60 truncate shrink min-w-0 max-w-[12rem]"
                                        title={`Local branches that follow it: ${b.tracked_by.join(", ")}`}>← {b.tracked_by.join(", ")}</span>
                                    )}
                                    <span className="text-[10px] text-muted truncate min-w-0 flex-1" title={b.subject}>{b.subject}</span>
                                    <span className="text-[10px] text-muted/70 shrink-0 w-24 text-right">{b.when}</span>
                                    {isCur ? <span className="text-[10px] text-brand w-16 text-right shrink-0">current</span> : (
                                      <button className="btn text-[10px] px-2 py-0.5 w-16 justify-center shrink-0" disabled={!!busy || !st.clean || !!away}
                                        title={away ? `${lname} is open in another worktree: ${away}`
                                          : !st.clean ? "Commit your changes first"
                                          : here ? `Switch to your local ${lname}`
                                          : `Make a local ${lname} that follows ${b.name}, and switch to it`}
                                        onClick={() => run("switch", () => api.gitSwitch(path, b.name))}>Check out</button>
                                    )}
                                  </div>
                                  );
                                })}
                              </div>
                            </>
                          )}
                        </>
                      )}
                    </>
                  )}

                  {tab === "history" && (
                    !hist ? <div className="text-xs text-muted">reading the history…</div> : (
                      <>
                        {hist.incoming.length > 0 && (
                          <>
                            <div className="text-[10px] uppercase tracking-wide text-warn/80 mb-1">
                              On {hist.upstream}, not here yet — a pull brings these
                            </div>
                            <div className="rounded-lg border border-warn/30 bg-warn/[0.03] divide-y divide-line/40 mb-4">
                              {hist.incoming.map((c) => (
                                <div key={c.hash} className="flex items-center gap-2 px-2.5 py-1.5 text-xs">
                                  <ArrowDown size={11} className="text-warn shrink-0" />
                                  <span className="font-mono text-[10px] text-muted shrink-0">{c.hash}</span>
                                  <span className="truncate min-w-0 flex-1" title={c.subject}>{c.subject}</span>
                                  <span className="text-[10px] text-muted/70 shrink-0">{c.author}</span>
                                  <span className="text-[10px] text-muted/70 shrink-0 w-24 text-right">{c.when}</span>
                                </div>
                              ))}
                            </div>
                          </>
                        )}
                        <div className="text-[10px] uppercase tracking-wide text-muted/70 mb-1">This branch</div>
                        <div className="relative rounded-lg border border-line/70">
                          {hist.commits.map((c, i) => (
                            <div key={c.hash} className="relative flex items-center gap-2 pl-6 pr-2.5 py-1.5 text-xs">
                              <span className={cls("absolute left-[11px] w-px bg-line", i === 0 ? "top-1/2 bottom-0" : i === hist.commits.length - 1 ? "top-0 bottom-1/2" : "inset-y-0")} />
                              <span className={cls("absolute left-[8px] h-[7px] w-[7px] rounded-full border",
                                c.unpushed ? "bg-brand border-brand" : "bg-panel border-muted/60")} />
                              <span className="font-mono text-[10px] text-muted shrink-0">{c.hash}</span>
                              <span className="truncate min-w-0" title={c.subject}>{c.subject}</span>
                              {c.refs.map((r) => <RefChip key={r} r={r} />)}
                              {c.unpushed && <span className="text-[9px] text-brand shrink-0">not pushed</span>}
                              <span className="flex-1" />
                              <span className="text-[10px] text-muted/70 shrink-0">{c.author}</span>
                              <span className="text-[10px] text-muted/70 shrink-0 w-24 text-right">{c.when}</span>
                            </div>
                          ))}
                          {!hist.commits.length && <div className="text-xs text-muted p-2">No commits yet.</div>}
                        </div>
                      </>
                    )
                  )}
                </div>

                {/* Footer: the verbs */}
                <div className="shrink-0 border-t border-line px-4 py-3 bg-panel2/30">
                  {tab === "changes" && (
                    <div className="mb-2">
                      <label className={label}>
                        Commit message
                        {changed > 0 && <span className="text-muted/60 font-normal"> · {changed} file{changed === 1 ? "" : "s"} will be included</span>}
                      </label>
                      <textarea className="input text-xs resize-none h-12" value={msg}
                        placeholder="what changed, and why  (Ctrl+Enter to commit)"
                        onChange={(e) => setMsg(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter" && (e.ctrlKey || e.metaKey) && msg.trim()) { e.preventDefault(); commit(); }
                        }} />
                    </div>
                  )}
                  {err && <div className="text-[11px] text-danger mb-2 whitespace-pre-wrap leading-snug">{err}</div>}
                  {note && !err && <div className="text-[11px] text-ok mb-2 whitespace-pre-wrap leading-snug">{note}</div>}
                  <div className="flex items-center gap-2 flex-wrap">
                    {gh?.authenticated && (
                      <span className="text-[10px] text-muted/60 flex items-center gap-1 mr-auto" title="the account gh is signed in as">
                        <Github size={11} /> {gh.login}
                      </span>
                    )}
                    {!gh?.authenticated && <span className="mr-auto" />}
                    {tab === "changes" && (
                      <button className="btn text-xs" disabled={!!busy || st.clean || !msg.trim()} onClick={commit}>
                        {busy === "commit" ? <Loader2 size={13} className="animate-spin" /> : <GitCommitHorizontal size={13} />} Commit
                      </button>
                    )}
                    <button className="btn text-xs" disabled={!!busy || !st.upstream}
                      title={st.upstream ? "Fast-forward only. git refuses, and changes nothing, if an incoming commit touches a file you changed." : "Push it first"}
                      onClick={() => run("pull", () => api.gitPull(path))}>
                      {busy === "pull" ? <Loader2 size={13} className="animate-spin" /> : <ArrowDown size={13} />}
                      Pull{st.behind ? ` (${st.behind})` : ""}
                    </button>
                    <button className="btn-primary text-xs" disabled={!!busy || !st.remote}
                      title={st.remote ? "Send this branch to its remote — never forced" : "There is no remote to push to yet"}
                      onClick={() => run("push", () => api.gitPush(path))}>
                      {busy === "push" ? <Loader2 size={13} className="animate-spin" /> : <ArrowUp size={13} />}
                      Push{st.ahead ? ` (${st.ahead})` : ""}
                    </button>
                  </div>
                </div>
              </>
            )}
        </div>
      </div>
    </>
  );
}
