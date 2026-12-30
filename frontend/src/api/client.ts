
import { announceSettings } from "../settingsChannel";
import type {
  EntryInfo,
  BoostStatus,
  RemoteStatus,
  KeyInfo,
  MissionOverview,
  PlanInfo,
  PluginInfo,
  SystemStats,
  WorkflowRun,
  WorkflowDetail,
  WorkflowAgentEvent,
  SubAgent,
  SubAgentClash,
  SubAgentDetail,
  RunningNow,
  StopResult,
} from "../types";

// EVERY REQUEST GETS A DEADLINE, because `fetch` has no timeout of its own.
//
// A browser opens at most six connections per origin over HTTP/1.1. When one endpoint became
// slow enough that a poll started before the previous one had returned, six of them filled the
// pool — and every other request in the app, the conversation feed included, sat in the
// browser's queue behind them. A queued request never settles and never rejects, so a caller
// holding a "one load at a time" latch waited on a promise that could not resolve: the chat
// stayed empty, in every pane, with an idle CPU and a healthy backend, until Ctrl+R.
//
// A deadline turns that into a visible, recoverable error instead of a permanent freeze.
//
// GET is a read, and no read in this app has any business taking a minute and a half. POST is an
// action and some legitimately run long — installing the CLI allows 900s, cloning a repo takes
// as long as the network does — so those keep no deadline unless the caller sets one.
const GET_TIMEOUT_MS = 90_000;

type Init = RequestInit & { timeoutMs?: number };

// ---------------------------------------------------------------------------
// ONE REQUEST FOR ONE QUESTION, when several parts of the page ask in the same instant.
//
// Four components poll `/api/mission/live-status`, four poll `/api/mission/agents` and three the
// project's `/context` — each for its own meter, each on its own timer. Measured across one workspace switch: 26 requests for the context of a single project and
// 24 for the agent list. Duplicates are not free even when each is fast, because a browser allows
// six connections per origin: they push the file tree and the conversation to the back of a queue
// the person is actually waiting on.
//
// THIS IS A POLL WINDOW, NOT A CACHE. 900ms is shorter than the fastest of those timers, so every
// meter still refreshes exactly as often as before — the window only collapses the pile-up.
// Anything not on this list is untouched: a send, a save and a one-off read all go straight out.
const SHARE_MS = 900;
const SHARE_RE = /^\/api\/(mission\/(live-status|agents))$|\/context$/;
const _shared = new Map<string, { at: number; p: Promise<unknown> }>();

async function req<T>(path: string, init?: Init): Promise<T> {
  const method = ((init || {}).method || "GET").toUpperCase();
  if (method !== "GET" || !SHARE_RE.test(path)) return send<T>(path, init);
  const now = Date.now();
  const hit = _shared.get(path);
  if (hit && now - hit.at < SHARE_MS) return hit.p as Promise<T>;
  const p = send<T>(path, init);
  _shared.set(path, { at: now, p });
  // A FAILURE IS NOT SHARED past the callers already holding it. Keeping a rejected promise for
  // the rest of the window would make one blip look like a whole second of them.
  p.catch(() => { if (_shared.get(path)?.p === p) _shared.delete(path); });
  if (_shared.size > 32) for (const [k, v] of _shared) if (now - v.at > SHARE_MS) _shared.delete(k);
  return p;
}

async function send<T>(path: string, init?: Init): Promise<T> {
  const { timeoutMs, ...rest } = init || {};
  const method = (rest.method || "GET").toUpperCase();
  const ms = timeoutMs ?? (method === "GET" ? GET_TIMEOUT_MS : 0);
  const ctl = ms > 0 ? new AbortController() : null;
  const timer = ctl ? window.setTimeout(() => ctl.abort(), ms) : 0;
  let res: Response;
  try {
    res = await fetch(path, {
      ...(ctl ? { signal: ctl.signal } : {}),
      ...rest,
      // `x-studio-origin: ui` says a PERSON asked for this. The backend files a job started by an
      // agent against that agent so it shows up as its subagent, and this header is what keeps
      // pressing Generate here from being filed as some running agent's delegation.
      headers: { "Content-Type": "application/json", "x-studio-origin": "ui", ...(rest.headers || {}) },
    });
  } catch (e: any) {
    // Name the failure. "AbortError" tells the user nothing; the timeout is the finding.
    if (e?.name === "AbortError") throw new Error(`timed out after ${Math.round(ms / 1000)}s`);
    throw e;
  } finally {
    if (timer) window.clearTimeout(timer);
  }
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const j = await res.json();
      detail = j.detail || JSON.stringify(j);
    } catch {
      /* ignore */
    }
    throw new Error(`${res.status} ${detail}`);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export interface PhoneStatus {
  awake: "work" | "always" | "off";
  on: boolean; running: boolean; error: string; port: number; code_live: boolean;
  addresses: { ip: string; network: string; away: boolean; url: string }[];
  devices: { id: string; name: string; paired: number; seen: number; ip: string; notify: boolean }[];
  away: { kind: "" | "cloudflare" | "tailscale"; url: string; link: string; error: string;
    step: "off" | "install" | "installing" | "signin" | "approve" | "starting" | "ready" | "error" };
}

export const api = {
  phoneStatus: () => req<PhoneStatus>("/api/phone"),
  phoneSwitch: (on: boolean) => req<PhoneStatus>("/api/phone", { method: "POST", body: JSON.stringify({ on }) }),
  phoneAway: (kind: "" | "cloudflare" | "tailscale", install = false) =>
    req<PhoneStatus>("/api/phone/away", { method: "POST", body: JSON.stringify({ kind, install }) }),
  phoneAwake: (mode: PhoneStatus["awake"]) => req<PhoneStatus>("/api/phone/awake", { method: "POST", body: JSON.stringify({ mode }) }),
  phoneCode: () => req<{ code: string; seconds: number }>("/api/phone/code", { method: "POST" }),
  phoneForget: (id: string) => req<PhoneStatus>(`/api/phone/devices/${encodeURIComponent(id)}`, { method: "DELETE" }),
  // system
  systemStats: () => req<SystemStats>("/api/system/stats"),
  systemInfo: () => req<any>("/api/system/info"),
  health: () => req<any>("/api/health"),
  sysVersion: () => req<{ version: string; build: string;
    /** the Python on disk has changed since this process imported it */
    code_stale?: boolean; code_now?: string; uptime_s?: number;
    /** when THIS backend process booted — it changing means the process was replaced */
    started_at?: number;
    busy?: { sessions: number; turns: number; agents: number; projects: string[];
      /** background agents a restart would strand — they lose the channel they report through */
      stranded?: { project: string; agent: string }[];
      /** sessions with nobody holding their stdin - a restart really does end these. Only ever
       *  a session started by a backend older than the keeper, so the list empties itself. */
      unkeepered?: string[] } }>("/api/system/version", { timeoutMs: 12_000 }),
  sysRestart: (force = false) => req<{ ok: boolean; restarting: boolean; error?: string;
    /** refused because a restart would strand background agents; call again with force */
    needs_force?: boolean;
    busy?: { turns: number; agents: number } }>("/api/system/restart",
    { method: "POST", body: JSON.stringify({ force }) }),
  // `agent` picks WHOSE skill library: Claude's home, or - for Codex, which has no skill loader of
  // its own - the shared library plus the project's `.agents/skills` and `.codex/skills`. The
  // enabled ones are delivered to a Codex thread as standing instructions
  // (`codex_app._skills_note`), so the list and its switches mean the same thing on both.
  skillsList: (projectId = "", agent = "") =>
    req<{ skills: import("../types").Skill[]; agent: string; groups?: import("../types").SkillGroup[] }>(
      `/api/skills?project_id=${encodeURIComponent(projectId)}&agent=${encodeURIComponent(agent)}`),
  skillToggle: (id: string, enabled: boolean, projectId = "", agent = "") =>
    req<{ ok: boolean; id: string; enabled: boolean; state: string; path?: string }>(
      `/api/skills/${encodeURIComponent(id)}`,
      { method: "POST", body: JSON.stringify({ enabled, project_id: projectId, agent }) }),
  skillsSync: () => req<import("../types").SkillSyncReport>("/api/skills/sync", { method: "POST" }),
  skillsPackExport: () => req<import("../types").SkillPackExport>("/api/skills/pack/export", { method: "POST" }),
  skillsPackImport: async (file: File, overwrite: boolean) => {
    const fd = new FormData();
    fd.append("file", file, file.name);
    const res = await fetch(`/api/skills/pack/import?overwrite=${overwrite}`, { method: "POST", body: fd });
    if (!res.ok) {
      const why = await res.json().then((j) => j?.detail).catch(() => "");
      throw new Error(why || `import failed (${res.status})`);
    }
    return res.json() as Promise<import("../types").SkillPackImport>;
  },

  // settings + keys
  settings: () => req<any>("/api/settings"),
  /** Every note a session is told, with its switch and what it costs per turn. Newer than some
   *  backends: the caller falls back to its own list on a 404. */
  agentNotes: () => req<{ notes: { key: string; label: string; on: boolean; default: boolean; tokens: number; needs?: string }[]; total: number }>("/api/settings/agent-notes"),
  // Saved, then announced: a page that reads a setting follows a change made here at once.
  updateSettings: (patch: any) =>
    req<any>("/api/settings", { method: "PUT", body: JSON.stringify({ patch }) })
      .then((r) => { announceSettings(patch); return r; }),
  // BOOST — the local economy behind the button beside the prompt. Its own endpoint rather than a
  // plain settings key, because switching it on also applies a profile of saving switches and
  // switching it off puts back exactly what that profile replaced; a settings write cannot do
  // either, and a button that only flipped a boolean would be a feature that did nothing.
  boostStatus: () => req<BoostStatus>("/api/boost"),
  boostSet: (on: boolean) =>
    req<BoostStatus>("/api/boost", { method: "PUT", body: JSON.stringify({ on }) }),
  /** What BOOST would do to THIS text, before anything is sent — so the rewrite is never
   *  something that happened to the user's words without them being able to see it. */
  boostPreview: (text: string) =>
    req<{ text: string; saved_chars: number; saved_tokens: number; changed: boolean;
          before_chars: number; after_chars: number; reasons: Record<string, number> }>(
      "/api/boost/preview", { method: "POST", body: JSON.stringify({ text }) }),
  boostForget: () => req<BoostStatus>("/api/boost/forget", { method: "POST" }),
  // REMOTE — the button above BOOST. Its own endpoint for the same reason BOOST has one: the
  // switch starts and stops the watcher thread that notifies the phone and routes the replies,
  // which a plain settings write cannot do.
  remoteStatus: () => req<RemoteStatus>("/api/remote"),
  remoteSet: (on: boolean) =>
    req<RemoteStatus>("/api/remote", { method: "PUT", body: JSON.stringify({ on }) }),
  /** Store the Discord bot token and channel id. The backend checks both before saving that they
   *  work, so a wrong id is reported here and not discovered hours later on the phone. */
  remoteConfig: (p: { token?: string; channel?: string; images?: boolean; min_turn_s?: number; poll_s?: number }) =>
    req<RemoteStatus>("/api/remote/config", { method: "PUT", body: JSON.stringify(p) }),
  remoteTest: () => req<RemoteStatus & { id?: string }>("/api/remote/test", { method: "POST" }),
  remoteForget: () => req<RemoteStatus>("/api/remote/forget", { method: "POST" }),
  graphifyStatus: () =>
    req<{ available: boolean; installing: boolean; error: string; venv: string }>("/api/graphify/status"),
  rtkStatus: () =>
    req<{ installed: boolean; installing: boolean; error: string; version: string;
          saved: { commands?: number; tokens_saved?: number; pct?: number } }>("/api/rtk/status"),
  webStatus: () =>
    req<{ available: boolean; installing: boolean; error: string; venv: string }>("/api/web/status"),
  graphifyPrebuild: (path: string) =>
    req<{ scheduled: boolean }>("/api/graphify/prebuild", { method: "POST", body: JSON.stringify({ path }) }),
  wsOpenBrowser: (path: string) =>
    req<{ ok: boolean; url: string; browser: string; error?: string; entry?: string;
          live?: boolean; stale?: boolean; dev_script?: string }>("/api/workspace/open-browser",
      { method: "POST", body: JSON.stringify({ path }) }),
  wsPreviewUrl: (path: string) =>
    req<{ url: string }>(`/api/workspace/preview-url?path=${encodeURIComponent(path)}`),
  // every page in a project that could BE the app, best first — the localhost menu
  wsEntries: (path: string) =>
    req<{ entries: EntryInfo[] }>(`/api/workspace/entries?path=${encodeURIComponent(path)}`),
  wsOpenUrl: (url: string) =>
    req<{ ok: boolean; url: string; browser: string; error?: string }>("/api/workspace/open-url",
      { method: "POST", body: JSON.stringify({ url }) }),
  wsStartDev: (path: string) =>
    req<{ ok: boolean; url?: string; script?: string; error?: string; log?: string[] }>(
      "/api/workspace/dev-server", { method: "POST", body: JSON.stringify({ path }) }),
  // output tokens per second: live for the current turn + every finished turn by model/effort
  missionSpeed: (projectId: string, allProjects = false) =>
    req<{
      live: { working: boolean; tps: number; tokens: number; gen_s: number; elapsed: number; model: string };
      by_model: { model: string; effort: string; turns: number; tokens: number; gen_s: number; tps: number; best: number }[];
      recent: { ts: number; model_short: string; effort: string; tokens: number; gen_s: number; wall_s: number; tps: number; wall_tps: number }[];
      turns: number;
    }>(`/api/mission/projects/${encodeURIComponent(projectId)}/speed${allProjects ? "?all_projects=true" : ""}`),
  missionTodos: (projectId: string) =>
    // `finished` = every phase ticked, so the panel can read as a record rather than a plan.
    // `runs` = how many sets have been written, so it knows whether there is history to offer.
    req<{ todos: { content: string; status: string; active_form: string; detail?: string }[]; ts?: string; done: number; total: number; source?: string; earlier?: number; finished?: boolean; runs?: number }>(
      `/api/mission/projects/${encodeURIComponent(projectId)}/todos`),
  lastAgent: (path: string) =>
    req<{ agent: string; at: number }>(`/api/mission/last-agent?path=${encodeURIComponent(path)}`),
  // NOT `liveStatus` — that name is already taken by the Claude-session live state below, and a
  // duplicate key in this object silently shadows one of them.
  /** The prompt-cache guard (backend cache_guard.py): per live Claude session, the size of the
   *  cached conversation, when its cache expires, and what the guard does next. */
  cacheGuardStatus: () =>
    req<{ enabled: boolean; min_tokens: number; after_s: number; image_shrink: boolean;
          compact_window: number;
          sessions: { project: string; ctx_tokens: number; cache_ttl_s: number; idle_s: number | null;
                      expires_in_s: number | null; guard_at: number; cli_version: string;
                      next: string }[] }>("/api/mission/cache-guard"),
  subagents: (projectId: string, files = false) =>
    req<{ agents: SubAgent[]; running: number; open: number; tokens: number; cache_read?: number }>(
      `/api/mission/projects/${encodeURIComponent(projectId)}/subagents${files ? "?files=true" : ""}`),
  subagent: (projectId: string, agentId: string) =>
    req<SubAgentDetail>(
      `/api/mission/projects/${encodeURIComponent(projectId)}/subagents/${encodeURIComponent(agentId)}`),
  /** EVERY subagent working right now, wherever it is. Asked of the disk by the backend, so it
   *  holds agents this process never streamed — the ones a restart used to hide — and agents in
   *  folders that are not registered workspaces. */
  agentsRunning: () =>
    req<{ rows: import("../types").RunningAgent[]; total: number; moving: number; at: number }>(
      "/api/mission/agents/running"),
  /** Which engines have a conversation in this folder, for the prompt history's tabs. */
  engineFeeds: (projectId: string) =>
    req<{ id: string; feeds: import("../types").EngineFeed[] }>(
      `/api/mission/projects/${encodeURIComponent(projectId)}/engine-feeds`),
  subagentClashes: (projectId: string, root: string) =>
    req<{ collisions: SubAgentClash[] }>(
      `/api/mission/projects/${encodeURIComponent(projectId)}/subagents/collisions?root=${encodeURIComponent(root)}`),
  outputStyles: () =>
    req<{ active: string; styles: { id: string; name: string; description: string; bundled: boolean; words: number }[] }>("/api/output-styles"),
  wsRenameRoot: (path: string, name: string) =>
    req<{ ok: boolean; id: string; name: string; path: string; old_path: string; migrated_sessions: number }>(
      "/api/workspace/rename-root", { method: "POST", body: JSON.stringify({ path, name }) }),
  claudeLimits: () =>
    req<{ ok: boolean; stale?: boolean; error?: string;
          limits: { kind: string; label: string; model: string; percent: number; resets_at: string }[] }>(
      "/api/auth/claude/limits"),
  // voice input (local Whisper) — status/enable are JSON; transcribe is multipart (raw fetch).
  voiceStatus: () =>
    req<{ installed: boolean; installing: boolean; install_error: string; ready: boolean; loading: boolean; device: string; model: string; worker_error: string; task: string;
      engine?: string; groq_model?: string; groq_key?: boolean; language?: string }>("/api/voice/status"),
  voiceEnable: () => req<any>("/api/voice/enable", { method: "POST" }),
  voiceTranscribe: async (blob: Blob, task: string) => {
    const fd = new FormData();
    fd.append("audio", blob, "audio.webm");
    fd.append("task", task);
    const res = await fetch("/api/voice/transcribe", { method: "POST", body: fd });
    return res.json() as Promise<{ text?: string; language?: string; error?: string }>;
  },
  keys: () => req<{ backend: string; keys: KeyInfo[] }>("/api/keys"),
  setKey: (name: string, value: string) =>
    req<any>(`/api/keys/${name}`, { method: "PUT", body: JSON.stringify({ value }) }),
  deleteKey: (name: string) => req<any>(`/api/keys/${name}`, { method: "DELETE" }),

  // plugins — every optional tab / background helper, on or off
  plugins: () => req<{ plugins: PluginInfo[] }>("/api/plugins"),
  setPlugins: (patch: Record<string, boolean>) =>
    req<{ plugins: PluginInfo[]; applied: any }>("/api/plugins", { method: "PUT", body: JSON.stringify({ patch }) }),

  // plans written in plan mode
  plans: () => req<{ plans: PlanInfo[] }>("/api/plans"),
  planFile: (file: string) => req<{ file: string; text: string }>(`/api/plans/file?file=${encodeURIComponent(file)}`),
  deletePlan: (file: string) => req<any>("/api/plans/delete", { method: "POST", body: JSON.stringify({ file }) }),
  // what runs right now: local servers + MCP helpers, their RAM, Stop (local_servers.py)
  runningNow: () => req<RunningNow>("/api/local-servers"),
  stopRunning: (ids: string[]) =>
    req<StopResult>("/api/local-servers/stop", { method: "POST", body: JSON.stringify({ ids }) }),
  stopAllRunning: (opts: { servers?: boolean; mcp?: boolean } = {}) =>
    req<StopResult>("/api/local-servers/stop-all", { method: "POST", body: JSON.stringify({ servers: true, mcp: true, ...opts }) }),
  mcpAutostart: (name: string, source: string, enabled: boolean) =>
    req<{ ok: boolean; error?: string }>("/api/local-servers/autostart",
      { method: "POST", body: JSON.stringify({ name, source, enabled }), timeoutMs: 90_000 }),

  // workspace (file explorer / editor)
  // Earlier phase sets. The agent rewrites its phase file whole, so without this the steps of a
  // finished build vanish the moment the next set is written.
  missionPhaseHistory: (projectId: string) =>
    req<{ runs: { started: number; ended: number; total: number; done: number;
                  phases: { content: string; status: string; detail?: string }[] }[] }>(
      `/api/mission/projects/${encodeURIComponent(projectId)}/phase-history`),

  wsRoots: () => req<import("../types").WorkspaceRoot[]>("/api/workspace/roots"),

  // ---- source control ----------------------------------------------------------------------
  // Status is a GET; everything that changes something is a POST you pressed. Push in particular
  // never rides along with anything else — it leaves the machine.
  gitStatus: (path: string) =>
    req<import("../types").GitStatus>(`/api/git/status?path=${encodeURIComponent(path)}`),
  gitGithub: () =>
    req<{ ok: boolean; installed: boolean; authenticated?: boolean; login?: string; error?: string }>(
      "/api/git/github"),
  gitCommit: (body: { path: string; message: string }) =>
    req<{ ok: boolean; error?: string; hash?: string; files?: number }>(
      "/api/git/commit", { method: "POST", body: JSON.stringify(body) }),
  gitPush: (path: string) =>
    req<{ ok: boolean; error?: string; message?: string; no_remote?: boolean }>(
      "/api/git/push", { method: "POST", body: JSON.stringify({ path }) }),
  gitPull: (path: string) =>
    req<{ ok: boolean; error?: string; message?: string }>(
      "/api/git/pull", { method: "POST", body: JSON.stringify({ path }) }),
  gitCreateRepo: (body: { path: string; name: string; private: boolean; push: boolean }) =>
    req<{ ok: boolean; error?: string; remote?: string; pushed?: boolean }>(
      "/api/git/github/create", { method: "POST", body: JSON.stringify(body) }),
  gitFetch: (path: string) =>
    req<{ ok: boolean; error?: string; message?: string; no_remote?: boolean; ahead?: number; behind?: number; fetched_at?: number }>(
      "/api/git/fetch", { method: "POST", body: JSON.stringify({ path }) }),
  gitBranches: (path: string) =>
    req<import("../types").GitBranches>(`/api/git/branches?path=${encodeURIComponent(path)}`),
  gitHistory: (path: string, n = 30) =>
    req<import("../types").GitHistory>(`/api/git/history?path=${encodeURIComponent(path)}&n=${n}`),
  gitSwitch: (path: string, branch: string) =>
    req<{ ok: boolean; error?: string; message?: string; branch?: string }>(
      "/api/git/switch", { method: "POST", body: JSON.stringify({ path, branch }) }),
  gitNewBranch: (path: string, branch: string) =>
    req<{ ok: boolean; error?: string; message?: string; branch?: string }>(
      "/api/git/branch", { method: "POST", body: JSON.stringify({ path, branch }) }),
  gitOverview: (fetch = false) =>
    req<{ ok: boolean; repos: import("../types").GitRepoRow[]; fetched: number; fetch_errors: number }>(
      `/api/git/overview${fetch ? "?fetch=true" : ""}`),
  gitPullAll: (paths: string[]) =>
    req<{ ok: boolean; pulled: number; refused: number; results: { path: string; ok: boolean; error?: string; message?: string }[] }>(
      "/api/git/pull-all", { method: "POST", body: JSON.stringify({ paths }) }),

  // ---- worktrees: several branches of one repo, open side by side, one agent each ----------
  // A worktree is a folder, and a folder is a workspace — so each one gets its own session,
  // transcript and agent with no extra plumbing. `map` is what lets the rail nest them.
  wtMap: () => req<{ roots: import("../types").WorkspaceRoot[] }>("/api/worktrees/map"),
  wtList: (path: string) =>
    req<{ ok: boolean; error?: string; worktrees: import("../types").Worktree[] }>(
      `/api/worktrees/list?path=${encodeURIComponent(path)}`),
  wtBranches: (path: string) =>
    req<{ ok: boolean; branches: string[]; taken: string[]; current: string }>(
      `/api/worktrees/branches?path=${encodeURIComponent(path)}`),
  wtSuggest: (path: string, name: string) =>
    req<{ dest: string }>(
      `/api/worktrees/suggest?path=${encodeURIComponent(path)}&name=${encodeURIComponent(name)}`),
  wtCreate: (body: { path: string; name: string; branch?: string; base?: string; dest?: string; existing_branch?: boolean }) =>
    req<{ ok: boolean; error?: string; path?: string; branch?: string; name?: string; root_error?: string }>(
      "/api/worktrees/create", { method: "POST", body: JSON.stringify(body) }),
  wtRemove: (body: { path: string; force?: boolean; delete_branch?: boolean }) =>
    req<{ ok: boolean; error?: string; dirty?: boolean }>(
      "/api/worktrees/remove", { method: "POST", body: JSON.stringify(body) }),

  // Terminals for the other coding agents. Separate from the chat on purpose: these CLIs draw
  // their own full-screen interface, so they get a pty and render themselves.
  terminalAgents: () => req<{ ok: boolean; error: string; agents: any[] }>("/api/terminal/agents"),
  terminalLaunch: (body: { agent: string; cwd: string; cols: number; rows: number; install: boolean; model?: string; effort?: string }) =>
    req<{ ok: boolean; id: string; label: string; error?: string; install?: string }>(
      "/api/terminal/launch", { method: "POST", body: JSON.stringify(body) }),
  // Hand a project's CONVERSATION to a real Claude Code terminal. Not a new chat: the backend
  // stops the streaming session and resumes the same session id, on the same transcript, so
  // closing the terminal hands everything typed there back to the feed.
  terminalClaude: (body: { project_id: string; cols: number; rows: number; model: string; permission_mode: string; effort: string; session: string; fresh: boolean; cwd: string }) =>
    req<{ ok: boolean; id?: string; error?: string; session_id?: string; cwd?: string }>(
      "/api/terminal/claude", { method: "POST", body: JSON.stringify(body) }),
  terminalClose: (tid: string) =>
    req<{ ok: boolean }>(`/api/terminal/${encodeURIComponent(tid)}`, { method: "DELETE" }),
  wsTree: (path: string) =>
    req<{ path: string; entries: import("../types").TreeEntry[] }>(`/api/workspace/tree?path=${encodeURIComponent(path)}`),
  wsFile: (path: string) => req<import("../types").FileResult>(`/api/workspace/file?path=${encodeURIComponent(path)}`),
  wsStat: (path: string) => req<{ path: string; mtime: number; size: number }>(`/api/workspace/stat?path=${encodeURIComponent(path)}`),
  wsChanges: (root: string, since: number) =>
    req<{ version: number; paths: string[] }>(`/api/workspace/changes?root=${encodeURIComponent(root)}&since=${since}`),
  wsSearch: (root: string, q: string, limit = 30) =>
    req<{ root: string; entries: import("../types").SearchEntry[] }>(`/api/workspace/search?root=${encodeURIComponent(root)}&q=${encodeURIComponent(q)}&limit=${limit}`),
  // `root` is the project the path was written in. Pass it whenever the path may be relative or a
  // bare name — otherwise a name that several open projects share resolves to the wrong one.
  wsRaw: (path: string, root = "") =>
    `/api/workspace/raw?path=${encodeURIComponent(path)}${root ? `&root=${encodeURIComponent(root)}` : ""}`,
  wsWrite: (path: string, text: string) =>
    req<{ path: string; size: number; mtime: number; ok: boolean }>("/api/workspace/file", { method: "PUT", body: JSON.stringify({ path, text }) }),
  wsMkdir: (path: string) => req<any>("/api/workspace/mkdir", { method: "POST", body: JSON.stringify({ path }) }),
  wsNewFile: (path: string) => req<any>("/api/workspace/newfile", { method: "POST", body: JSON.stringify({ path }) }),
  wsDelete: (path: string) => req<any>("/api/workspace/delete", { method: "POST", body: JSON.stringify({ path }) }),
  wsNewProject: (parent: string, name: string) =>
    req<import("../types").WorkspaceRoot & { ok: boolean }>("/api/workspace/new-project", { method: "POST", body: JSON.stringify({ parent, name }) }),
  /** Folders on this machine that look like projects and are not open yet; `add` opens them all. */
  wsDiscover: (add = false) =>
    req<{ found: { path: string; name: string }[]; added: number }>("/api/workspace/discover", { method: "POST", body: JSON.stringify({ add }) }),
  wsAddRoot: (path: string) =>
    req<import("../types").WorkspaceRoot & { ok: boolean }>("/api/workspace/add-root", { method: "POST", body: JSON.stringify({ path }) }),
  wsRemoveRoot: (path: string) =>
    req<any>("/api/workspace/remove-root", { method: "POST", body: JSON.stringify({ path }) }),
  wsUploadImage: async (projectPath: string, blob: Blob, filename = "paste.png") => {
    const fd = new FormData();
    fd.append("project_path", projectPath);
    fd.append("file", blob, filename);
    const res = await fetch("/api/workspace/upload-image", { method: "POST", body: fd });
    if (!res.ok) throw new Error(`upload failed (${res.status})`);
    return res.json() as Promise<{ path: string; ok: boolean }>;
  },
  wsRename: (path: string, name: string) =>
    req<{ ok: boolean; path: string; name: string }>("/api/workspace/rename", { method: "POST", body: JSON.stringify({ path, name }) }),
  wsMove: (path: string, destDir: string) =>
    req<{ ok: boolean; path: string }>("/api/workspace/move", { method: "POST", body: JSON.stringify({ path, dest_dir: destDir }) }),
  wsCopy: (path: string, destDir: string) =>
    req<{ ok: boolean; path: string; name: string }>("/api/workspace/copy", { method: "POST", body: JSON.stringify({ path, dest_dir: destDir }) }),
  // where a chat link actually points (for "copy full path") — same resolver as the thumbnail
  /** Is this exact file there? No search by name: a miss is a 404 at once. */
  /** The first of these places that exists (absolute, or from the user's own folder). One call
   *  for every place a name written in a chat answer can be. */
  wsFirst: (paths: string[], under: string[] = [], name = "") =>
    req<{ path: string; index: number }>("/api/workspace/first",
      { method: "POST", body: JSON.stringify({ paths, under, name }) }),
  wsExists: (path: string) =>
    req<{ path: string }>(`/api/workspace/resolve?strict=1&path=${encodeURIComponent(path)}`),
  wsResolve: (path: string, root = "") =>
    req<{ path: string }>(`/api/workspace/resolve?path=${encodeURIComponent(path)}${root ? `&root=${encodeURIComponent(root)}` : ""}`),
  wsReveal: (path: string, root = "") =>
    req<{ ok: boolean }>("/api/workspace/reveal", { method: "POST", body: JSON.stringify({ path, root }) }),
  wsRun: (path: string) =>
    req<{ ok: boolean; action?: string; url?: string; ext?: string }>("/api/workspace/run", { method: "POST", body: JSON.stringify({ path }) }),
  wsOpen: (path: string, root = "") =>
    req<{ ok: boolean; path?: string }>("/api/workspace/open", { method: "POST", body: JSON.stringify({ path, root }) }),
  wsImport: (src: string, destDir: string) =>
    req<{ ok: boolean; path: string; name: string }>("/api/workspace/import", { method: "POST", body: JSON.stringify({ src, dest_dir: destDir }) }),
  wsUploadFile: async (destDir: string, file: File) => {
    const fd = new FormData();
    fd.append("dest_dir", destDir);
    fd.append("file", file, file.name);
    const res = await fetch("/api/workspace/upload-file", { method: "POST", body: fd });
    if (!res.ok) throw new Error(`upload failed (${res.status})`);
    return res.json() as Promise<{ ok: boolean; path: string; name: string }>;
  },

  // mission control (Claude Code projects)
  mission: (force = false) => req<MissionOverview>(`/api/mission/overview${force ? "?force=true" : ""}`),
  missionRail: () => req<{ projects: Record<string, { last: number; awaiting: boolean; elapsed?: number }> }>("/api/mission/rail"),
  missionOpen: (path: string, target: "vscode" | "folder" = "vscode") =>
    req<any>("/api/mission/open", { method: "POST", body: JSON.stringify({ path, target }) }),
  missionFeed: (projectId: string, limit = 50, session = "", kinds = "") =>
    req<import("../types").FeedResponse>(
      `/api/mission/projects/${encodeURIComponent(projectId)}/feed?limit=${limit}${session ? `&session=${encodeURIComponent(session)}` : ""}${kinds ? `&kinds=${encodeURIComponent(kinds)}` : ""}`,
      { timeoutMs: 30_000 },
    ),
  missionSessions: (projectId: string) =>
    req<{ id: string; sessions: import("../types").Session[] }>(`/api/mission/projects/${encodeURIComponent(projectId)}/sessions`),
  missionUsage: (provider = "auto", force = false) =>
    req<import("../types").UsageSummary>(`/api/mission/usage?provider=${encodeURIComponent(provider)}${force ? "&force=true" : ""}`,
      { timeoutMs: 60_000 }),
  /** The Dashboard's plan panel: the two subscriptions and what the turn ledger says about the
   *  work. Separate from `missionUsage` because it asks BOTH accounts at once and adds the
   *  renewal dates and the per-model / per-project counts. Newer than some backends - the caller
   *  falls back to a dash on a 404. */
  planDashboard: (days = 7, force = false) =>
    req<import("../types").PlanDashboard>(
      `/api/mission/dashboard?days=${days}${force ? "&force=true" : ""}`, { timeoutMs: 60_000 }),
  usageAccounts: () => req<{ accounts: import("../types").UsageAccount[] }>("/api/mission/usage/accounts", { timeoutMs: 60_000 }),
  missionContext: (projectId: string) =>
    req<import("../types").ContextInfo>(`/api/mission/projects/${encodeURIComponent(projectId)}/context`, { timeoutMs: 12_000 }),
  mcpServers: (projectId: string) =>
    req<import("../types").McpServers>(`/api/mcp/servers?project_id=${encodeURIComponent(projectId)}`),
  mcpServersCheck: (projectId: string) =>
    req<import("../types").McpServers>(`/api/mcp/servers/check?project_id=${encodeURIComponent(projectId)}`, { method: "POST", timeoutMs: 45_000 }),
  mcpServerSwitch: (projectId: string, name: string, on: boolean) =>
    req<import("../types").McpServers>("/api/mcp/servers",
      { method: "POST", body: JSON.stringify({ project_id: projectId, name, on }) }),
  claudeStatus: () => req<{ available: boolean; path: string; models: string[]; modes: string[]; efforts: string[]; agents: import("../types").AgentInfo[];
    /** models the CLI offers that this account was refused on a real turn, keyed by model id */
    model_access?: Record<string, { reason: string; at: number }> }>("/api/mission/claude"),
  agentSpend: () => req<{ total: number; today: number; month: number; turns: number; projects: number;
    by_model: Record<string, number>; top: { project: string; cost: number; turns: number }[];
    days: Record<string, number>; cap?: { limit: number; spent: number; enabled: boolean; over: boolean };
    budgets?: { key: string; label: string; used: number; limit: number; percent: number }[] }>("/api/mission/spend"),
  // What the money BOUGHT, per tool and per kind of round trip. Prices each request from the
  // transcript's own token counts, so it is arithmetic rather than the CLI's per-process running
  // total — see cost_breakdown.py. Parsing a long transcript takes seconds; poll it slowly.
  spendBreakdown: (project: string) => req<{ ok: boolean; note?: string; round_trips: number; total: number;
    by_tool: { tool: string; calls: number; cost: number; percent: number; per_call: number }[];
    by_kind: { kind: string; messages: number; cost: number; percent: number }[];
    by_model: { model: string; messages: number; cost: number; basis: string }[];
    context: { files?: number; messages: number;
               spread: { label: string; messages: number; percent: number }[] } }>(
    `/api/mission/spend/breakdown?project=${encodeURIComponent(project)}`),
  claudeVersion: () => req<{ path: string; version: string; latest: string; next: string; newest: string;
    update_available: boolean; on_channel: string; checked_at: number; checking: boolean; busy: string[] }>("/api/mission/claude/version"),
  claudeInstall: (target: string) => req<{ ok: boolean; target: string; version: string; output: string }>(
    "/api/mission/claude/install", { method: "POST", body: JSON.stringify({ target }) }),
  missionAgents: () => req<{ agents: import("../types").AgentInfo[] }>("/api/mission/agents"),
  // Codex: each call may wait for the Codex app-server to start (about a second, once)
  codexStatus: (fresh = false) =>
    req<import("../types").CodexStatus>(`/api/codex/status${fresh ? "?fresh=true" : ""}`, { timeoutMs: 60_000 }),
  codexRecheck: () =>
    req<import("../types").CodexStatus>("/api/codex/recheck", { method: "POST", timeoutMs: 60_000 }),
  codexLogin: (kind: "chatgpt" | "device" | "apikey", api_key = "") =>
    req<{ ok: boolean; error?: string; opened?: boolean; login?: import("../types").CodexStatus["login"];
      account?: { signed_in: boolean; auth: string; email: string; plan: string } }>(
      "/api/codex/login", { method: "POST", body: JSON.stringify({ kind, api_key }), timeoutMs: 60_000 }),
  codexLoginCancel: () => req<{ ok: boolean }>("/api/codex/login/cancel", { method: "POST", timeoutMs: 30_000 }),
  codexLogout: () => req<{ ok: boolean; error?: string }>("/api/codex/logout", { method: "POST", timeoutMs: 30_000 }),
  codexModels: (refresh = false) =>
    req<{ models: import("../types").CodexModel[]; default: string; error: string }>(
      `/api/codex/models${refresh ? "?refresh=true" : ""}`, { timeoutMs: 60_000 }),
  codexSandbox: (cwd = "") =>
    req<{ ok: boolean; started?: boolean; error?: string }>(
      "/api/codex/sandbox", { method: "POST", body: JSON.stringify({ cwd }), timeoutMs: 60_000 }),
  codexInstall: (update = true) =>
    req<{ ok: boolean; running?: boolean; error?: string }>(
      "/api/codex/install", { method: "POST", body: JSON.stringify({ update }), timeoutMs: 30_000 }),
  /** Drop one Codex conversation from the Studio's list. With `rollout` it also moves Codex's own
   *  rollout file into an archive folder — the way out of a conversation that is too large to
   *  reopen. `project` is the feed id the session list was fetched with. */
  codexForgetConversation: (project: string, thread: string, rollout: boolean) =>
    req<{ ok: boolean; error?: string; freed_bytes: number; rollout_moved: boolean }>(
      "/api/codex/conversations/forget",
      { method: "POST", body: JSON.stringify({ project, thread, rollout }), timeoutMs: 60_000 }),
  missionSlash: (projectId = "") => req<{ commands: import("../types").SlashCommand[] }>(`/api/mission/slash-commands${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`),
  sessionSend: (projectId: string, body: { message: string; model: string; permission_mode: string; fork: boolean; images?: string[]; effort?: string; thinking?: boolean; steer?: boolean; agent?: string; new_session?: boolean; session?: string; path?: string; one_m?: boolean; confirm_respawn?: boolean; companions?: { id: string; model?: string; effort?: string; permission_mode?: string }[] }) =>
    req<any>(`/api/mission/projects/${encodeURIComponent(projectId)}/send`, { method: "POST", body: JSON.stringify(body) }),
  /** The approval mode picked for a folder and agent, kept by the server so every device agrees. */
  sessionMode: (projectId: string, agent: string) =>
    req<{ mode: string }>(`/api/mission/projects/${encodeURIComponent(projectId)}/mode?agent=${encodeURIComponent(agent)}`),
  sessionModeSet: (projectId: string, agent: string, mode: string) =>
    req<{ ok: boolean }>(`/api/mission/projects/${encodeURIComponent(projectId)}/mode`, { method: "PUT", body: JSON.stringify({ agent, mode }) }),
  sessionSending: (projectId: string) =>
    req<{ sending: boolean; pending?: number }>(`/api/mission/projects/${encodeURIComponent(projectId)}/sending`),
  liveStatus: () => req<{ statuses: Record<string, boolean>;
    agents?: Record<string, string>;
    agent_feeds?: Record<string, {root:string;agent:string;count:number}>;
    work?: Record<string, import("../types").LiveWork>;
    /** subagents in flight per project: writing right now PLUS dispatched and quiet */
    running_agents?: Record<string, number>;
    /** of those, the ones that have not written for 90s. A background agent sits quiet inside a
     *  long tool call, so this is normal — it is only worth saying so the count can be explained
     *  rather than making the user wonder why nothing is moving. */
    quiet_agents?: Record<string, number>;
    /** the honest total — the map above is keyed by both the prefixed and the bare id */
    running_agents_total?: number }>("/api/mission/live-status", { timeoutMs: 12_000 }),

  /** Who is blocked on a question, who is working, how many are quiet — across every project. */
  missionAttention: () =>
    req<{ ok: boolean; off?: boolean; at: number;
      counts: { blocked: number; working: number; idle: number; agents: number };
      rows: { id: string; path: string; name: string; state: "blocked" | "working" | "idle";
              agents: number; since: number; why: string; todo: string }[] }>(
      "/api/mission/attention", { timeoutMs: 12_000 }),

  // scheduled (delayed) messages
  scheduledList: () => req<{ jobs: import("../types").ScheduledJob[]; paused?: boolean }>("/api/mission/scheduled"),
  /** Pause or resume every scheduled and recurring message at once. */
  schedulePause: (paused: boolean) =>
    req<{ paused: boolean }>("/api/mission/scheduled/paused", { method: "PUT", body: JSON.stringify({ paused }) }),
  scheduleCreate: (body: { project_id: string; path?: string; root_name?: string; message: string; send_at: number; model?: string; permission_mode?: string; effort?: string; fork?: boolean; thinking?: boolean; agent?: string; new_session?: boolean; session?: string; images?: string[]; repeat_weekdays?: number[]; repeat_time?: string }) =>
    req<import("../types").ScheduledJob>("/api/mission/scheduled", { method: "POST", body: JSON.stringify(body) }),
  scheduleCancel: (id: string) => req<{ ok: boolean }>(`/api/mission/scheduled/${encodeURIComponent(id)}`, { method: "DELETE" }),
  liveState: (projectId: string) =>
    req<{ working: boolean; tokens: number; activity: string; elapsed: number; text: string; kind: string; compacting: boolean }>(`/api/mission/projects/${encodeURIComponent(projectId)}/live`, { timeoutMs: 12_000 }),
  sessionAgentLog: (projectId: string, lines = 120) =>
    req<{ id: string; log: string; sending: boolean }>(`/api/mission/projects/${encodeURIComponent(projectId)}/agent-log?lines=${lines}`),
  /** `agent` = "codex" stops only the Codex turn; left out, the Claude session stops (and a Codex
   *  turn in the same folder with it). */
  sideAsk: (projectId: string, body: { question: string; id: string; agent: string; model: string; effort: string;
                                      permission_mode: string; session: string; path: string }) =>
    req<{ ok: boolean; id?: string; answer?: string; seconds?: number; error?: string; cancelled?: boolean }>(
      `/api/mission/projects/${encodeURIComponent(projectId)}/ask`, { method: "POST", body: JSON.stringify(body) }),
  sideEarlier: (projectId: string, agent: string, session: string) =>
    req<{ session: string; items: { id: string; question: string; answer: string; seconds: number }[] }>(
      `/api/mission/projects/${encodeURIComponent(projectId)}/ask?agent=${encodeURIComponent(agent)}&session=${encodeURIComponent(session)}`),
  sideClear: (projectId: string, agent: string, session: string) =>
    req<{ ok: boolean }>(`/api/mission/projects/${encodeURIComponent(projectId)}/ask?agent=${encodeURIComponent(agent)}&session=${encodeURIComponent(session)}`,
      { method: "DELETE" }),
  sideCancel: (id: string) => req<{ ok: boolean }>(`/api/mission/ask/${encodeURIComponent(id)}/cancel`, { method: "POST" }),
  sessionCancel: (projectId: string, agent = "") =>
    req<any>(`/api/mission/projects/${encodeURIComponent(projectId)}/cancel-send${agent ? `?agent=${encodeURIComponent(agent)}` : ""}`, { method: "POST" }),
  sessionRewind: (projectId: string, body: { uuid: string; message: string; model?: string; permission_mode?: string; fork?: boolean; effort?: string; thinking?: boolean; session?: string; path?: string; restore_files?: boolean }) =>
    req<any>(`/api/mission/projects/${encodeURIComponent(projectId)}/rewind`, { method: "POST", body: JSON.stringify(body) }),

  // checkpoints (review & revert AI edits)
  ckptList: (projectId: string) =>
    req<{ id: string; checkpoints: import("../types").Checkpoint[] }>(`/api/mission/projects/${encodeURIComponent(projectId)}/checkpoints`),
  ckptCreate: (projectId: string, label = "", agent = "") =>
    req<{ ok: boolean; id?: string; file_count?: number; partial?: boolean; error?: string }>(`/api/mission/projects/${encodeURIComponent(projectId)}/checkpoints`, { method: "POST", body: JSON.stringify({ label, agent }) }),
  ckptDiff: (projectId: string, cid: string) =>
    req<{ ok: boolean; id: string; ts: number; label: string; changed: number; changes: import("../types").CheckpointChange[]; error?: string }>(`/api/mission/projects/${encodeURIComponent(projectId)}/checkpoints/${encodeURIComponent(cid)}/diff`),
  /** `busy` comes back when another agent is writing in this folder; send again with `force`
   *  only after the user has said yes. */
  ckptRestore: (projectId: string, cid: string, files?: string[], force = false) =>
    req<{ ok: boolean; restored?: number; files?: string[]; error?: string; busy?: string[] }>(`/api/mission/projects/${encodeURIComponent(projectId)}/checkpoints/${encodeURIComponent(cid)}/restore`, { method: "POST", body: JSON.stringify({ files: files || null, force }) }),

  // --- Workflows (the Workflow tool's multi-agent runs) ---
  workflows: (limit = 80) =>
    req<{ workflows: WorkflowRun[]; live: number; total: number }>(`/api/workflows?limit=${limit}`),
  workflow: (projectId: string, runId: string) =>
    req<WorkflowDetail>(`/api/workflows/${encodeURIComponent(projectId)}/${encodeURIComponent(runId)}`),
  workflowAgent: (projectId: string, runId: string, agentId: string) =>
    req<{ events: WorkflowAgentEvent[]; file?: string; error?: string; prompt?: string; tokens?: number; toolCalls?: number;
          toolCounts?: { name: string; count: number }[]; files?: { path: string; count: number }[] }>(
      `/api/workflows/${encodeURIComponent(projectId)}/${encodeURIComponent(runId)}/agent/${encodeURIComponent(agentId)}`),

  // --- Claude login state + in-app re-login (when auth fails with a 401) ---
  claudeAuth: () =>
    req<{ ok: boolean; needs_login: boolean; logged_in: boolean; reason: string; source: string; since?: number | null; plan: string; expires_at?: number | null }>("/api/auth/claude"),
  claudeLogin: () =>
    req<{ ok: boolean; error?: string; command?: string }>("/api/auth/claude/login", { method: "POST" }),
  claudeRecheck: () =>
    req<{ ok: boolean; needs_login: boolean; logged_in: boolean; reason: string }>("/api/auth/claude/recheck", { method: "POST" }),
  // Several Claude accounts, one in use. A switch asks the CLI to confirm, so it can take seconds.
  claudeAccounts: () => req<import("../types").ClaudeAccounts>("/api/auth/claude/accounts", { timeoutMs: 30_000 }),
  claudeAccountSwitch: (account: string) =>
    req<import("../types").ClaudeAccounts>("/api/auth/claude/accounts/switch",
      { method: "POST", body: JSON.stringify({ account }), timeoutMs: 90_000 }),
  claudeAccountForget: (account: string) =>
    req<import("../types").ClaudeAccounts>("/api/auth/claude/accounts/forget",
      { method: "POST", body: JSON.stringify({ account }), timeoutMs: 30_000 }),
  claudeAccountAdd: () =>
    req<{ ok: boolean; error?: string }>("/api/auth/claude/accounts/add", { method: "POST", timeoutMs: 30_000 }),
  delegateStop: (jobId: string) =>
    req<{ ok: boolean; error?: string }>("/api/delegate/stop", { method: "POST", body: JSON.stringify({ job_id: jobId }) }),
  claudeAccountAgent: (account: string) =>
    req<{ ok: boolean; error?: string }>("/api/auth/claude/accounts/agent",
      { method: "POST", body: JSON.stringify({ account }), timeoutMs: 30_000 }),
  claudeAccountAddCancel: () =>
    req<{ ok: boolean }>("/api/auth/claude/accounts/add/cancel", { method: "POST", timeoutMs: 30_000 }),
};
