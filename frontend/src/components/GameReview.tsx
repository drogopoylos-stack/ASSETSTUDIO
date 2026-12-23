import { useEffect, useRef, useState } from "react";
import {
  Box,
  Check,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Columns2,
  Crosshair,
  Download,
  Film,
  FolderOpen,
  Headphones,
  ImageIcon,
  LoaderCircle,
  Maximize,
  Minimize2,
  MapPin,
  Save,
  Trash2,
  X,
} from "lucide-react";
import { api, type GameAsset } from "../api/client";
import type { AgentInfo, WorkspaceRoot, FeedEvent } from "../types";
import { AgentMark } from "./ExplorerAgents";
import { mountReview } from "./reviewScene";
import { snapshots, capture, type Capture } from "./reviewHistory";
import "./gameReview.css";

type Props = {
  root: WorkspaceRoot;
  roots: WorkspaceRoot[];
  changeRoot: (r: WorkspaceRoot) => void;
  providers: AgentInfo[];
  wide: boolean;
  expand: () => void;
  close: () => void;
  onDraft: (text: string, agent: string) => void;
};
type Job = {
  id: string;
  name: string;
  task: string;
  at: number;
  files: string[];
  state: string;
  detail?: string;
};
const icons: Record<string, typeof Box> = {
  Models: Box,
  Art: ImageIcon,
  Audio: Headphones,
  Video: Film,
};
const stamp = (ms: number) =>
  ms
    ? new Date(ms).toLocaleTimeString([], {
        hour: "2-digit",
        minute: "2-digit",
      })
    : "";
const norm = (s: string) =>
  s.replace(/\\/g, "/").toLowerCase().replace(/^\.\//, "");
const base = (s: string) => s.split("/").pop();
const viewable = (f: GameAsset) => /\.(glb|obj|ply|stl)$/i.test(f.file);
const srcOf = (f: GameAsset) =>
  f.galleryId
    ? "/api/workspace/generated/" + f.galleryId
    : (viewable(f) && !f.file.toLowerCase().endsWith(".glb")
        ? api.wsModel(f.path)
        : api.wsRaw(f.path)) +
      "&v=" +
      f.version;
function activity(agent: AgentInfo, lines: FeedEvent[]) {
  const rows: Job[] = [];
  lines.forEach((e, i) => {
    const sub = e.agent;
    if (!sub && e.kind !== "tool") return;
    const result = lines[i + 1]?.kind === "result" ? lines[i + 1] : null;
    const ok = result?.ok ?? e.ok;
    const files = sub?.touched?.edited.map((v) => v.path) || [];
    if (
      e.tool === "ImageGen" &&
      e.ok &&
      lines[i + 1]?.kind === "text" &&
      lines[i + 1].text
    )
      files.push(lines[i + 1].text!);
    if (e.diff && e.subtitle && e.ok!==false) files.push(e.subtitle);
    const task =
      sub?.description ||
      [
        e.title || e.tool,
        e.subtitle || e.command || base(norm(e.imagePath || "")),
      ]
        .filter(Boolean)
        .join(" · ");
    if (!task) return;
    rows.push({
      id: agent.id,
      name: agent.name,
      at: (e.at || 0) * 1000,
      task: task.slice(0, 200),
      files: files.map(norm),
      state: sub?.running
        ? "running"
        : sub?.status ||
          (ok === false ? "error" : ok === true ? "done" : "recorded"),
      detail: result?.text?.slice(0, 600),
    });
  });
  return rows.reverse().slice(0, 35);
}

function useActivity(root: WorkspaceRoot, providers: AgentInfo[]) {
  const [jobs, setJobs] = useState<Job[]>([]);
  const ids = providers.map((a) => a.id).join(",");
  useEffect(() => {
    let live = true,
      timer = 0;
    async function read() {
      if (!document.hidden) {
        const teams = await Promise.all(
          providers.map(async (a) => {
            const pid = (a.id === "claude" ? "" : a.id + "--") + root.id;
            const feed = await api.missionFeed(pid, 80).catch(() => null);
            return activity(a, feed?.lines || []);
          }),
        );
        if (!live) return;
        const list = await api.workflows(100).catch(() => null);
        const runs =
          list?.workflows
            .filter(
              (r) =>
                r.project_id === root.id ||
                r.project_id.endsWith("--" + root.id),
            )
            .slice(0, 3) || [];
        const details = await Promise.all(
          runs.map((r) =>
            api.workflow(r.project_id, r.runId).catch(() => null),
          ),
        );
        const work = details.flatMap(
          (r) =>
            r?.agents.map((a) => ({
              id: "",
              name: a.label,
              task:
                a.lastToolSummary || a.phaseTitle || a.promptPreview || r.name,
              state: a.state,
              files: [],
              at: a.lastProgressAt || r.updatedMs,
              detail: a.resultPreview || a.promptPreview,
            })) || [],
        );
        if (live)
          setJobs([...teams.flat(), ...work].sort((a, b) => b.at - a.at));
      }
      if (live) timer = window.setTimeout(read, 7000);
    }
    read();
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [root.id, ids]);
  return jobs;
}

function Stage({
  f,
  prior,
  wide,
  onStats,
  thumbnail,
  annotate,
}: {
  annotate: (s: string) => void;
  thumbnail: (url: string) => void;
  f: GameAsset;
  prior?: Capture;
  wide: boolean;
  onStats: (s: string) => void;
}) {
  const [pin, pinning] = useState(false);
  const host = useRef<HTMLDivElement>(null);
  const scene = useRef<ReturnType<typeof mountReview>>();
  const [cut, split] = useState(50),
    [compare, toggle] = useState(wide),
    [old, setOld] = useState("");
  const url = srcOf(f),
    model = viewable(f);
  useEffect(() => {
    if (!prior) {
      setOld("");
      return;
    }
    const link = URL.createObjectURL(prior.blob);
    setOld(link);
    toggle(true);
    return () => URL.revokeObjectURL(link);
  }, [prior]);
  useEffect(() => {
    if (wide && model) toggle(true);
  }, [wide]);
  useEffect(() => {
    onStats("");
    if (!model || !host.current) return;
    try {
      scene.current = mountReview(host.current, url, old, onStats, thumbnail);
    } catch {
      onStats("Preview unavailable");
    }
    return () => {
      scene.current?.destroy();
      scene.current = undefined;
    };
  }, [url, old]);
  const canCompare = model || (!!old && f.kind === "Art");
  const active = canCompare && compare;
  useEffect(
    () => scene.current?.split(active ? cut : 0),
    [active, cut, url, old],
  );
  return (
    <div className="gr-stage">
      {model ? (
        <div ref={host} className="absolute inset-0" />
      ) : f.kind === "Art" ? (
        <>
          <img
            src={url}
            alt={f.file}
            onLoad={(e) =>
              onStats(
                e.currentTarget.naturalWidth +
                  " × " +
                  e.currentTarget.naturalHeight,
              )
            }
            onError={() => onStats("Preview unavailable")}
          />
          {active && (
            <img
              src={old}
              alt="Saved version"
              style={{ clipPath: "inset(0 " + (100 - cut) + "% 0 0)" }}
            />
          )}
        </>
      ) : f.kind === "Audio" ? (
        <>
          <Headphones size={56} />
          <audio controls src={url} />
        </>
      ) : f.kind === "Video" ? (
        <video controls src={url} />
      ) : (
        <button onClick={() => api.wsOpen(f.path)}>Open {base(f.file)}</button>
      )}
      {active && (
        <>
          <span className="gr-tag">{old ? "Saved" : "Wireframe"}</span>
          <span className="gr-tag right">Current</span>
          <div
            className="gr-split"
            style={{ left: cut + "%" }}
            role="slider"
            aria-label="Compare versions"
            tabIndex={0}
            aria-valuenow={cut}
            onKeyDown={(e) => {
              if (e.key.startsWith("Arrow"))
                split(
                  Math.max(
                    1,
                    Math.min(99, cut + (e.key === "ArrowLeft" ? -3 : 3)),
                  ),
                );
            }}
            onPointerDown={(e) =>
              e.currentTarget.setPointerCapture(e.pointerId)
            }
            onPointerMove={(e) => {
              if (e.currentTarget.hasPointerCapture(e.pointerId)) {
                const b =
                  e.currentTarget.parentElement!.getBoundingClientRect();
                split(
                  Math.max(
                    1,
                    Math.min(99, ((e.clientX - b.left) * 100) / b.width),
                  ),
                );
              }
            }}
          >
            <i>
              <ChevronLeft size={16} />
              <ChevronRight size={16} />
            </i>
          </div>
        </>
      )}
      {!active && <span className="gr-tag">{base(f.file)}</span>}
      {pin && (
        <button
          className="absolute inset-0 !cursor-crosshair"
          aria-label="Mark a point on current asset"
          onClick={(e) => {
            const rect = e.currentTarget.getBoundingClientRect();
            let x = (e.clientX - rect.left) / rect.width,
              y = (e.clientY - rect.top) / rect.height;
            if (model) {
              const part = scene.current?.locate(x, y);
              if (!part) return;
              annotate(part);
            } else {
              const img =
                host.current?.querySelector("img") ||
                e.currentTarget.parentElement?.querySelector("img");
              if (!img || !img.naturalWidth) return;
              const scale = Math.min(
                rect.width / img.naturalWidth,
                rect.height / img.naturalHeight,
              );
              x = ((x - 0.5) * rect.width) / (img.naturalWidth * scale) + 0.5;
              y = ((y - 0.5) * rect.height) / (img.naturalHeight * scale) + 0.5;
              if (x < 0 || y < 0 || x > 1 || y > 1) return;
              annotate(
                "Image point " +
                  Math.round(x * 100) +
                  "% from left, " +
                  Math.round(y * 100) +
                  "% from top",
              );
            }
            pinning(false);
          }}
        >
          <span className="absolute bottom-3 rounded bg-black/80 p-2">
            Click the area to review
          </span>
        </button>
      )}
      <div className="gr-float">
        {(model || f.kind === "Art") && (
          <button
            title="Mark a point for feedback"
            aria-pressed={pin}
            onClick={() => {
              toggle(false);
              pinning(!pin);
            }}
          >
            <MapPin size={16} />
          </button>
        )}
        {model && (
          <button title="Reset camera" onClick={() => scene.current?.reset()}>
            <Crosshair size={16} />
          </button>
        )}
        {canCompare && (
          <button
            title="Compare"
            aria-pressed={active}
            onClick={() => toggle(!compare)}
          >
            <Columns2 size={16} />
          </button>
        )}
        <button title="Show in folder" onClick={() => api.wsReveal(f.path)}>
          <FolderOpen size={16} />
        </button>
      </div>
    </div>
  );
}
export default function GameReview({
  root,
  roots,
  changeRoot,
  providers,
  wide,
  expand,
  close,
  onDraft,
}: Props) {
  const [thumbs, setThumbs] = useState<Record<string, string>>({});
  const [inventory, setData] =
    useState<Awaited<ReturnType<typeof api.gameAssets>>>();
  const [refresh, bump] = useState(0),
    [saving, busy] = useState(false),
    [error, fail] = useState("");
  const [kind, filter] = useState("All"),
    [status, scope] = useState(""),
    [chosen, pick] = useState("");
  const [stats, report] = useState(""),
    [query, search] = useState("");
  const feedback = useRef<HTMLTextAreaElement>(null);
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [history, setHistory] = useState<Capture[]>([]),
    [version, select] = useState("");
  const [agent, target] = useState<string | null>(null);
  const activityRows = useActivity(root, providers);
  const [source, showSource] = useState("linked");
  const [grid, showGrid] = useState(false);
  const providerName = (id: string) =>
    providers.find((a) => a.id === id)?.name || id;
  const jobs = activityRows.filter(
    (j) => ["", "linked", "unknown"].includes(source) || j.id === source,
  );
  useEffect(() => {
    let live = true,
      timer = 0;
    async function read() {
      if (!document.hidden)
        try {
          const data = await api.gameAssets(root.path);
          if (live) setData(data);
        } catch {
          if (live)
            fail("Could not load assets. Check the backend connection.");
        }
      if (live) timer = window.setTimeout(read, 7000);
    }
    read();
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [refresh, root.path]);
  const files = inventory?.assets || [];
  const byPath = new Map<string, Job[]>();
  for (const j of activityRows)
    for (const path of j.files) {
      const hits = byPath.get(path) || [];
      hits.push(j);
      byPath.set(path, hits);
    }
  const sources = new Map<string, Record<string, string>>();
  const counts = new Map<string, number>();
  for (const a of files) {
    const tags = { ...a.sources };
    if (a.file.startsWith(".studio-uploads/codex/")) tags.codex = "Generated";
    for (const j of [
      ...(byPath.get(norm(a.path)) || []),
      ...(byPath.get(norm(a.file)) || []),
    ])
      if (j.id && j.state !== "error") tags[j.id] ??= "Edited";
    sources.set(a.file, tags);
    for (const id of Object.keys(tags))
      counts.set(id, (counts.get(id) || 0) + 1);
  }
  const attributed = files.filter(
    (a) => Object.keys(sources.get(a.file)!).length,
  );
  const all =
    source === "linked"
      ? attributed
      : source === "unknown"
        ? files.filter((a) => !Object.keys(sources.get(a.file)!).length)
        : source
          ? files.filter((a) => sources.get(a.file)?.[source])
          : files;
  const options = Array.from(
    new Set([
      "claude",
      "codex",
      ...providers
        .filter((a) => /deepseek|river/i.test(a.name + a.id))
        .map((a) => a.id),
      ...counts.keys(),
    ]),
  );
  const choose = (id: string) => {
    showSource(id);
    pick("");
    scope("");
    filter("All");
    search("");
  };
  const items = all.filter(
    (a) =>
      (!status || a.status === status) &&
      (kind === "All" || a.kind === kind) &&
      a.file.toLowerCase().includes(query.toLowerCase()),
  );
  const f = items.find((a) => a.file === chosen) || items[0];
  const key = f?.file + "@" + f?.version;
  const note = notes[key] || "";
  const linked = (a: GameAsset): Job[] =>
    Object.entries(sources.get(a.file) || {}).map(([id, action]) => ({
      id,
      name: providerName(id),
      at: a.modified,
      task: action + " · " + base(a.file),
      files: [a.file],
      state: "recorded",
    }));
  const related = f
    ? [...(byPath.get(norm(f.path)) || []), ...(byPath.get(norm(f.file)) || [])]
    : [];
  const owners = f ? linked(f) : [];
  for (const j of owners)
    if (!related.some((r) => r.id === j.id)) related.push(j);
  const groups = Array.from(
    new Set([
      ...options
        .filter(
          (id) =>
            counts.has(id) && (!source || source === "linked" || source === id),
        )
        .map(providerName),
      ...jobs.map((j) => j.name),
    ]),
  );
  const [rev, reload] = useState(0);
  useEffect(() => {
    let live = true;
    setHistory([]);
    select("");
    target(null);
    if (f)
      snapshots(f.path)
        .then((h) => {
          if (live) setHistory(h);
        })
        .catch(() => fail("Local history unavailable"));
    return () => {
      live = false;
    };
  }, [key, rev]);
  const strip = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = strip.current?.querySelector<HTMLElement>("[aria-pressed=true]");
    if (!grid && el && strip.current) {
      const box = strip.current;
      if (
        el.offsetLeft < box.scrollLeft ||
        el.offsetLeft + el.offsetWidth > box.scrollLeft + box.clientWidth
      )
        box.scrollLeft = el.offsetLeft - 10;
    }
  }, [key, kind, status, query]);
  const prior = history.find(
    (h) => h.version === version && h.version !== f?.version,
  );
  async function act(work: () => Promise<unknown>) {
    if (saving) return;
    busy(true);
    fail("");
    try {
      await work();
      bump((x) => x + 1);
    } catch (e: any) {
      fail(e.message);
    } finally {
      busy(false);
    }
  }
  function decide(decision: string) {
    return api.reviewAsset({
      path: root.path,
      file: f.file,
      version: f.version,
      decision,
    });
  }
  const exportList = () => {
    const blob = new Blob(
      [
        JSON.stringify(
          all
            .filter((a) => a.status === "approved")
            .map((a) => ({ file: a.file, version: a.version })),
          null,
          2,
        ),
      ],
      { type: "application/json" },
    );
    const link = document.createElement("a");
    link.download = "approved-assets.json";
    link.href = URL.createObjectURL(blob);
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  };
  const row = (j: Job, i: number) => (
    <details key={j.name + j.at + i} className="gr-row">
      <summary>
        <span className={"gr-state " + j.state}>
          {j.state === "running" ? (
            <LoaderCircle className="animate-spin" size={14} />
          ) : j.state === "done" || j.state === "completed" ? (
            <CheckCircle2 size={14} />
          ) : j.state === "error" ? (
            <X size={14} />
          ) : (
            "•"
          )}
        </span>
        {!wide && (
          <>
            <AgentMark id={j.id} />
            <strong>{j.name}</strong>
          </>
        )}
        <span className="truncate">{j.task}</span>
        <small>{stamp(j.at)}</small>
      </summary>
      <p>
        {j.task} · {j.state}
        <br />
        {j.detail}
      </p>
    </details>
  );
  const team = (
    <section className="gr-team">
      <h3>
        {wide
          ? "Team activity"
          : related.length
            ? "Asset activity"
            : "Recent project activity"}
      </h3>
      {!groups.length && !related.length && (
        <p>No agent activity recorded for this project yet.</p>
      )}
      {wide
        ? groups.map((name) => {
            const list = jobs.filter((j) => j.name === name);
            const id =
              list[0]?.id ||
              options.find((id) => providerName(id) === name) ||
              "";
            const outputs = all.filter((a) => sources.get(a.file)?.[id]);
            return (
              <details key={name} open className="gr-group">
                <summary>
                  <AgentMark id={id} size={22} />
                  <strong>{name}</strong>
                  <small>
                    {outputs.length
                      ? outputs.length + (outputs.length===1?" asset":" assets")
                      : list.length + (list.length===1?" event":" events")}
                  </small>
                </summary>
                <div>
                  {outputs.slice(0, 3).map((a) => (
                    <button
                      key={a.file}
                      className="gr-task"
                      aria-pressed={a === f}
                      onClick={() => {
                        choose(id);
                        pick(a.file);
                        showGrid(false);
                      }}
                    >
                      <CheckCircle2 size={15} className="text-ok" />
                      <span className="truncate">
                        {base(a.file)}
                        <small>
                          {sources.get(a.file)?.[id]} · {stamp(a.modified)}
                        </small>
                      </span>
                    </button>
                  ))}
                  {outputs.length > 3 && (
                    <button
                      className="text-brand"
                      onClick={() => {
                        choose(id);
                        showGrid(true);
                      }}
                    >
                      View all {outputs.length}
                    </button>
                  )}
                  {list.slice(0, 3).map(row)}
                  {list.length > 3 && (
                    <details>
                      <summary className="text-muted text-xs py-2">
                        {list.length - 3} more events
                      </summary>
                      {list.slice(3).map(row)}
                    </details>
                  )}
                </div>
              </details>
            );
          })
        : (related.length ? related : jobs).slice(0, 8).map(row)}
    </section>
  );
  const selected =
    agent ?? owners.find((j) => providers.some((a) => a.id === j.id))?.id ?? "";
  const inspector = f && (
    <section className="gr-inspect">
      {wide && (
        <div className="gr-identity">
          {f.kind === "Art" || thumbs[key] ? (
            <img src={f.kind === "Art" ? srcOf(f) : thumbs[key]} alt="" />
          ) : (
            <Box size={22} />
          )}
          <div className="min-w-0">
            <strong className="block truncate" title={f.file}>
              {base(f.file)}
            </strong>
            <small className={f.status}>
              {f.status === "pending" ? "Ready for review" : f.status}
            </small>
          </div>
        </div>
      )}
      <details open={wide}>
        <summary>
          <h3>Version history</h3>
          <button
            title="Save current preview locally"
            disabled={saving || !(viewable(f) || f.kind === "Art")}
            onClick={(e) => {
              e.preventDefault();
              act(async () => {
                await capture(f, srcOf(f), note);
                reload((x) => x + 1);
              });
            }}
          >
            <Save size={14} /> Snapshot
          </button>
        </summary>
        <p className="break-all">{f.file}</p>
        <div className="gr-record">
          <span className="gr-dot" />
          <strong>Current</strong>
          <small>{new Date(f.modified).toLocaleString()}</small>
        </div>
        {owners.slice(0, 3).map((j, i) => (
          <div className="gr-record" key={i}>
            <AgentMark id={j.id} />
            {j.name}
            <span className="truncate">{j.task}</span>
          </div>
        ))}
        {!owners.length && (
          <p>
            No verified agent. Link this version manually if you know who made
            it.
          </p>
        )}
        <select
          className="gr-assign"
          aria-label="Assign asset to agent"
          disabled={saving}
          value={
            Object.keys(f.sources || {}).find(
              (id) => f.sources?.[id] === "Assigned",
            ) || ""
          }
          onChange={(e) => {
            const provider = e.target.value;
            act(() =>
              api.reviewAsset({
                path: root.path,
                file: f.file,
                version: f.version,
                provider,
              }),
            );
          }}
        >
          <option value="">Automatic attribution</option>
          {providers.map((a) => (
            <option value={a.id} key={a.id}>
              Assign to {a.name}
            </option>
          ))}
        </select>
        {history.map((h) => (
          <div key={h.version} className="gr-record">
            <button
              disabled={h.version === f.version}
              aria-pressed={version === h.version}
              title={h.note}
              onClick={() => select(version === h.version ? "" : h.version)}
            >
              {new Date(h.time).toLocaleString()}{" "}
              {h.version === f.version ? "Saved" : "Compare"}
            </button>
            <button
              title="Remove local snapshot"
              onClick={() =>
                act(async () => {
                  await snapshots(f.path, undefined, h.version);
                  reload((x) => x + 1);
                })
              }
            >
              <Trash2 size={13} />
            </button>
          </div>
        ))}
        {!history.length && (
          <p>Save a snapshot to compare future edits to this image or model.</p>
        )}
      </details>
      {wide && (
        <div>
          <h3>Test results</h3>
          {jobs
            .filter((j) =>
              /\b(test|pytest|vitest|qa|lint|check|build)\b/i.test(j.task),
            )
            .slice(0, 5)
            .map((j, i) => (
              <div key={i} className="gr-record" title={j.task}>
                <span className="truncate">
                  {j.name} · {j.task}
                </span>
                <small className={j.state}>{j.state}</small>
              </div>
            ))}
          <p>Project checks from recent activity</p>
        </div>
      )}
      <div className="gr-feedback">
        <h3>Feedback</h3>
        <textarea
          ref={feedback}
          placeholder="Add a review note…"
          value={note}
          onChange={(e) => setNotes({ ...notes, [key]: e.target.value })}
        />
        <select
          aria-label="Feedback recipient"
          value={selected}
          onChange={(e) => target(e.target.value)}
        >
          <option value="">Current chat</option>
          {providers.map((a) => (
            <option key={a.id} value={a.id}>
              {a.name}
            </option>
          ))}
        </select>
      </div>
    </section>
  );
  const actions = f && (
    <div className="gr-actions">
      <button
        disabled={saving}
        title="Flag for changes and prepare an unsent message"
        onClick={() =>
          act(async () => {
            await decide("rejected");
            onDraft(
              "Please revise " +
                (f.galleryId ? f.path : f.file) +
                " (version " +
                f.version +
                "). " +
                note,
              selected,
            );
          })
        }
      >
        Request changes
      </button>
      <button
        className="primary"
        disabled={saving || f.status === "approved"}
        onClick={() => act(() => decide("approved"))}
      >
        <Check size={16} />
        {f.status === "approved" ? "Approved" : "Approve"}
      </button>
    </div>
  );
  return (
    <div className={"game-review " + (wide ? "expanded" : "docked")}>
      <header>
        <strong>
          <Box size={17} /> Game review
        </strong>
        <select
          className="gr-project"
          aria-label="Review workspace"
          value={root.path}
          onChange={(e) => {
            const next = roots.find((r) => r.path === e.target.value);
            if (next) changeRoot(next);
          }}
        >
          {roots.map((r) => (
            <option key={r.path} value={r.path}>
              {r.name}
            </option>
          ))}
        </select>
        <button
          title={
            inventory?.partial
              ? "Export filtered approvals · partial project scan (30,000 entries)"
              : "Export approved list"
          }
          onClick={exportList}
          disabled={!inventory}
        >
          <Download size={15} />
        </button>
        <button
          title={wide ? "Restore split view" : "Expand game review"}
          onClick={expand}
        >
          {wide ? (
            <>
              <Minimize2 size={16} /> Restore
            </>
          ) : (
            <Maximize size={16} />
          )}
        </button>
        <button title="Close game review" onClick={close}>
          <X size={17} />
        </button>
      </header>
      <nav className="gr-sources" aria-label="Generation source">
        <button
          aria-pressed={source === "linked"}
          onClick={() => choose("linked")}
        >
          Generations <b>{attributed.length}</b>
        </button>
        {options.map((id) => (
          <button
            key={id}
            title={providerName(id)}
            aria-pressed={source === id}
            onClick={() => choose(id)}
          >
            <AgentMark id={id} />
            {id === "codex"
              ? "GPT · Codex"
              : id === "claude"
                ? "Claude"
                : id === "river"
                  ? "DeepSeek · River"
                  : providerName(id)}{" "}
            <b>{counts.get(id) || 0}</b>
          </button>
        ))}
        <select
          aria-label="Asset source"
          value={source}
          onChange={(e) => choose(e.target.value)}
        >
          <option value="linked">All generations</option>
          <option value="">All project assets ({files.length})</option>
          <option value="unknown">
            Unassigned ({files.length - attributed.length})
          </option>
          {Array.from(new Set([...options, ...providers.map((p) => p.id)])).map(
            (id) => (
              <option key={id} value={id}>
                {providerName(id)} ({counts.get(id) || 0})
              </option>
            ),
          )}
        </select>
      </nav>
      <div className="gr-tools">
        {inventory?.partial && (
          <small title="Project scan limited to 30,000 entries">
            Partial scan
          </small>
        )}
        <label>
          <input
            disabled={saving || !inventory}
            type="checkbox"
            checked={!!inventory?.manual}
            onChange={(e) => {
              const manual = e.target.checked;
              scope("");
              act(() => api.reviewAsset({ path: root.path, manual }));
            }}
          />
          {inventory?.manual ? "Manual review" : "Auto-accept"}
        </label>
        {[
          ["", "All"],
          ["pending", "Queue"],
          ["approved", "Approved"],
          ["rejected", "Changes"],
        ].map(([value, label]) => (
          <button
            key={value}
            aria-pressed={status === value}
            onClick={() => scope(value)}
          >
            {label}{" "}
            {value === "pending" &&
              all.filter((a) => a.status === value).length}
          </button>
        ))}
      </div>
      {error && (
        <button className="text-danger" onClick={() => fail("")}>
          {error} ×
        </button>
      )}
      {inventory?.indexing && <p>Indexing earlier agent sessions…</p>}

      <main>
        {wide && team}
        <section className="gr-center">
          {f ? (
            <>
              <Stage
                key={key}
                f={f}
                prior={prior}
                wide={wide}
                onStats={report}
                annotate={(part) => {
                  setNotes({
                    ...notes,
                    [key]: note + (note ? "\n" : "") + part + " — ",
                  });
                  feedback.current?.focus();
                }}
                thumbnail={(url) => setThumbs((t) => ({ ...t, [key]: url }))}
              />
              <div className="gr-caption">
                {owners[0] && <AgentMark id={owners[0].id} size={17} />}
                <strong className="truncate" title={f.file}>
                  {base(f.file)}
                </strong>
                <small>{stats}</small>
                <small className={f.status}>{f.status}</small>
                <button
                  title="Previous asset"
                  onClick={() =>
                    pick(
                      items[
                        (items.indexOf(f) + items.length - 1) % items.length
                      ].file,
                    )
                  }
                >
                  <ChevronLeft size={16} />
                </button>
                <button
                  title="Next asset"
                  onClick={() =>
                    pick(items[(items.indexOf(f) + 1) % items.length].file)
                  }
                >
                  <ChevronRight size={16} />
                </button>
              </div>
            </>
          ) : (
            <div className="gr-stage">
              <Box size={36} />
              {!inventory
                ? "Loading assets…"
                : all.length
                  ? "No assets match these filters"
                  : "No matching outputs recorded here"}
              {inventory && (
                <button onClick={() => choose("")}>
                  Browse all project assets ({files.length})
                </button>
              )}
            </div>
          )}
          <div className="gr-tabs">
            <button aria-pressed={grid} onClick={() => showGrid(!grid)}>
              {grid ? "Filmstrip" : "Grid"} · {items.length}
            </button>
            {["All", ...Object.keys(icons)].map((k) => {
              const Icon = icons[k];
              return (
                <button
                  key={k}
                  aria-pressed={kind === k}
                  onClick={() => filter(k)}
                >
                  {Icon && <Icon size={14} />}
                  {k}
                </button>
              );
            })}
            <input
              type="search"
              placeholder="Find asset"
              value={query}
              onChange={(e) => search(e.target.value)}
            />
          </div>
          <div
            ref={strip}
            className={"gr-strip" + (grid ? " gr-grid" : "")}
            onWheel={(e) => {
              if (!grid && !e.deltaX) e.currentTarget.scrollLeft += e.deltaY;
            }}
          >
            {items.map((a) => {
              const Icon = icons[a.kind],
                owner = linked(a)[0];
              return (
                <button
                  key={a.file}
                  title={a.file}
                  aria-pressed={a === f}
                  onClick={() => {
                    pick(a.file);
                    showGrid(false);
                  }}
                >
                  {a.kind === "Art" ? (
                    <img
                      loading="lazy"
                      src={
                        a.galleryId
                          ? srcOf(a) + "?thumbnail=true"
                          : api.wsRaw(a.path) + "&w=256&v=" + a.version
                      }
                    />
                  ) : thumbs[a.file + "@" + a.version] ? (
                    <img src={thumbs[a.file + "@" + a.version]} />
                  ) : (
                    <Icon size={26} />
                  )}
                  <span>
                    <span className="truncate">{base(a.file)}</span>
                    {owner && <AgentMark id={owner.id} size={13} />}
                  </span>
                </button>
              );
            })}
          </div>
        </section>
        {!wide && team}
        {f && (
          <div className="gr-side">
            {inspector}
            {wide && actions}
          </div>
        )}
      </main>
      {!wide && actions}
    </div>
  );
}
