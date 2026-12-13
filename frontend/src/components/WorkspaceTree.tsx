import { useMemo } from "react";
import { AgentMark } from "./ExplorerAgents";
import { Bot, Check, CornerDownRight, GitBranch } from "lucide-react";
import type { WorkspaceRoot } from "../types";
import { cls } from "./ui";

// The workspace list, drawn as one tree.
//
// A repository is not one folder. It is a checkout, the worktrees branched off it, and any
// subfolder opened on its own so an agent reads less — and the rail used to list all of them
// flat, side by side, with nothing saying they were the same repository. Six rows, one project.
//
// Here the folder icon of a primary checkout is its own button. Click it and the rest of that
// repository opens underneath, indented against a guide line, each child saying which branch or
// which subfolder it is. Only a primary can open: a worktree IS a child, and a twisty on it
// would imply a level that does not exist.
//
// The same component draws the pinned strip and the Workspaces panel, so the two can never
// disagree about what belongs to what.

export interface TreeRow { r: WorkspaceRoot; kids: WorkspaceRoot[] }

/** What a project is doing, for its colour in the list (2026-11-22, the owner's layout: a colour
 *  marker and an icon per state, the list itself left in the owner's own order).
 *  working = an agent runs · asks = its last turn ended on a question to you · done = finished
 *  while you looked elsewhere · idle · sleeping = nothing for 7 days. */
export type WsState = "working" | "asks" | "asks_old" | "done" | "idle" | "sleeping";

/** The marker colour on the left edge of a row; none for idle and sleeping. */
export const WS_MARK: Record<WsState, string> = {
  working: "rgb(var(--c-brand))", asks: "rgb(var(--c-warn))", asks_old: "", done: "rgb(var(--c-ok))", idle: "", sleeping: "",
};

/** Group roots into heads and their repository siblings, keeping the caller's order. */
export function buildTree(all: WorkspaceRoot[], shown?: WorkspaceRoot[]): TreeRow[] {
  const heads = shown || all;
  return heads.map((r) => ({
    r,
    kids: r.kind === "primary" && r.repo
      ? all
          .filter((x) => x.repo === r.repo && x.path !== r.path)
          .sort((a, b) => (a.kind === b.kind ? a.name.localeCompare(b.name)
            : a.kind === "worktree" ? -1 : 1))
      : [],
  }));
}

export interface WorkspaceTreeProps {
  category?: (r:WorkspaceRoot)=>string|undefined;
  chats?: (r:WorkspaceRoot)=>React.ReactNode;
  toggleChats?: (r:WorkspaceRoot)=>void;
  rows: TreeRow[];
  activePath?: string;
  /** which repositories are showing their children, keyed by git dir */
  open: Record<string, boolean>;
  onToggle: (key: string) => void;
  onSelect: (r: WorkspaceRoot) => void;
  onContext?: (r: WorkspaceRoot, x: number, y: number) => void;
  /** the state of a workspace id — see WsState */
  statusOf: (id: string) => WsState;
  /** the short time on the right of a row: how long it has worked, or how long since it did */
  timeOf?: (id: string) => string;
  /** subagents in flight in that workspace */
  fanoutOf: (id: string) => number;
  /** of those, how many are quiet rather than writing - for the tooltip only */
  quietOf?: (id: string) => number;
  /** which engine is working there, and the colour it was given in Settings → Models */
  agentOf?: (id: string) => string;
  colourOf?: (id: string) => string;
  /** drag support — only the pinned strip reorders, so this is optional */
  drag?: {
    path: string | null;
    onStart: (r: WorkspaceRoot, e: React.DragEvent) => void;
    onEnd: () => void;
  };
  compact?: boolean;
}

export function WorkspaceTree(p: WorkspaceTreeProps) {
  return (
    <div className={cls("space-y-0.5", p.compact && "text-[11px]")}>
      {p.rows.map(({ r, kids }) => {
        const openKids = kids.length > 0 && !!p.open[r.repo || r.path];
        return (
          <div key={r.path} data-project-path={r.path}>
            <Row p={p} x={r} kids={kids} openKids={openKids} child={false} />
            {p.chats?.(r)}
            {/* One continuous guide line for the whole group, not a segment per row. Drawn on
                the container because `space-y` between rows breaks a per-row border into
                dashes — which reads as a dotted style choice rather than as a tree. The 14px
                offset puts it under the centre of the folder icon above it. */}
            {openKids && (
              <div className="ml-[14px] border-l border-line/70">
                {kids.map((kid) => (
                  <div key={kid.path}><Row p={p} x={kid} kids={[]} openKids={false} child />{p.chats?.(kid)}</div>
                ))}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}

function Row({ p, x, kids, openKids, child }: {
  p: WorkspaceTreeProps; x: WorkspaceRoot; kids: WorkspaceRoot[]; openKids: boolean; child: boolean;
}) {
  const st = p.statusOf(x.id);
  const n = p.fanoutOf(x.id);
  const q = p.quietOf ? p.quietOf(x.id) : 0;
  const category = p.category?.(x);
  const colour = (st === "working" ? p.colourOf?.(x.id) : category) || "";
  const working = st === "working" && colour;
  const d = p.drag;
  return (
    <div role="button" tabIndex={0}
      onClick={() => p.onSelect(x)}
      onKeyDown={(e) => { if (e.target !== e.currentTarget) return; if (e.key === "Enter" || e.key === " ") { e.preventDefault(); p.onSelect(x); } }}
      title={`${x.path}${x.branch ? `\non branch ${x.branch}` : ""}${d ? "\ndrag into a pane to open it there" : ""}`}
      draggable={!!d && !child}
      onDragStart={d && !child ? (e) => d.onStart(x, e) : undefined}
      onDragEnd={d ? () => d.onEnd() : undefined}
      onContextMenu={p.onContext ? (e) => { e.preventDefault(); e.stopPropagation(); p.onContext!(x, e.clientX, e.clientY); } : undefined}
      style={WS_MARK[st] ? {
        boxShadow: `inset 3px 0 0 ${working || WS_MARK[st]}`,
        backgroundColor: working ? `color-mix(in srgb, ${working} ${p.activePath === x.path ? 19 : 9}%, transparent)` : undefined,
      } : undefined}
      className={cls("group w-full flex items-center gap-1.5 rounded text-xs text-left cursor-pointer",
        child ? "pl-2 pr-2 py-1" : "px-2 py-1",
        p.activePath === x.path ? "bg-brand/15 text-text" : "text-muted hover:bg-panel2 hover:text-text",
        st === "sleeping" && p.activePath !== x.path && "opacity-50",
        d?.path === x.path && "opacity-50")}>
      {child && st !== "working" ? (
        x.kind === "worktree"
          ? <GitBranch size={12} className="text-brand shrink-0" />
          : <CornerDownRight size={12} className="text-accent shrink-0" />
      ) : kids.length > 0 ? (
        <button className="p-0 -m-0.5 rounded shrink-0 text-muted/60 hover:text-brand"
          title={openKids
            ? "Hide this repository's other folders"
            : `Show this repository's ${kids.length} other folder${kids.length > 1 ? "s" : ""} — worktrees and scoped folders`}
          onClick={(e) => { e.stopPropagation(); p.onToggle(x.repo || x.path); }}>
          <StateIcon st={st} colour={colour} who={p.agentOf ? p.agentOf(x.id) : ""} />
        </button>
      ) : <StateIcon st={st} colour={colour} who={p.agentOf ? p.agentOf(x.id) : ""} />}

      <span className="truncate flex-1 min-w-0">{x.name}</span>
      {category && st !== "idle" && st !== "sleeping" &&
        <span className="rounded-full shrink-0 w-1.5 h-1.5" style={{background:working || category}}/>}
      {p.toggleChats && <button title="Toggle agent chats" className="opacity-0 group-hover:opacity-100 focus:opacity-100 hover:text-brand"
        onClick={e=>{e.stopPropagation();p.toggleChats?.(x);}}><Bot size={13}/></button>}

      {/* a worktree's whole point is which branch it is on; a scoped folder's is which folder */}
      {child && x.kind === "worktree" && x.branch && (
        <span className="shrink-0 text-[10px] font-mono text-brand/70 truncate max-w-[6rem]">{x.branch}</span>
      )}
      {child && x.kind === "subfolder" && x.rel && (
        <span className="shrink-0 text-[10px] font-mono text-muted/50 truncate max-w-[6rem]">./{x.rel}</span>
      )}
      {x.dirty && <span className="shrink-0 h-1.5 w-1.5 rounded-full bg-warn" title="uncommitted changes" />}

      {/* shut, the head still says how many folders it is hiding */}
      {!child && kids.length > 0 && !openKids && (
        <span className="shrink-0 text-[10px] font-mono text-muted/45 tabular-nums"
          title={`${kids.length} more folder${kids.length > 1 ? "s" : ""} in this repository`}>{kids.length}</span>
      )}

      {/* Subagents in flight, immediately left of the status dot. "Working" alone cannot tell one
          agent from a fan-out of nine, and those are the difference between a minute and an hour. */}
      {n > 0 && (
        <span className="shrink-0 text-[10px] font-mono tabular-nums px-1 rounded bg-brand/15 text-brand"
          style={working ? {color:working,backgroundColor:`color-mix(in srgb, ${working} 15%, transparent)`} : undefined}
          title={q ? `${n} subagent${n > 1 ? "s" : ""} here: ${n - q} writing, ${q} quiet inside a long step`
                   : `${n} subagent${n > 1 ? "s" : ""} running here`}>{n}</span>
      )}
      {/* The time, where the spinner used to be (2026-11-22, the owner's layout): how long a
          working one has run, otherwise how long ago it last did anything. */}
      {st === "asks" || st === "asks_old"
        ? <span className={cls("shrink-0 text-[10px]", st === "asks" ? "text-warn" : "text-muted/60")}>asks</span>
        : p.timeOf && p.timeOf(x.id) ? (
          <span style={working ? {color:working} : undefined} className={cls("shrink-0 text-[10px] font-mono tabular-nums",
            st === "working" ? "text-brand" : st === "done" ? "text-ok/80" : "text-muted/60")}>{p.timeOf(x.id)}</span>
        ) : null}
    </div>
  );
}

/** The shape at the left of a project row: what it is doing, in place of the folder
 *  (2026-11-22, the owner's pick from mockup D). One shape per state, so it reads without colour
 *  too: an agent icon works, a diamond asks, a tick is done, a ring is idle, a faint ring sleeps. */
function StateIcon({ st, colour, who }: { st: WsState; colour: string; who: string }) {
  const box = "shrink-0 flex items-center justify-center w-[13px] h-[13px]";
  if (st === "working") {
    const c = colour || "rgb(var(--c-brand))";
    return (
      <span className="relative shrink-0 flex items-center" title={`${who || "claude"} is working here`}>
        <AgentMark id={who || "claude"} color={c} size={17}/>
        <span className="absolute -bottom-0.5 -right-0.5 rounded-full w-1.5 h-1.5 animate-pulse" style={{background:c}}/>
      </span>
    );
  }
  if (st === "asks")
    return <span className={box} title="Its last answer ends with a question to you"><span className="h-[8px] w-[8px] rotate-45 rounded-[1.5px] bg-warn" /></span>;
  // A question left unanswered for over an hour: still a question, no longer urgent - grey.
  if (st === "asks_old")
    return <span className={box} title="It asked you something more than an hour ago"><span className="h-[8px] w-[8px] rotate-45 rounded-[1.5px] bg-muted/50" /></span>;
  if (st === "done")
    return <span className={box} title="Finished while you looked at another project"><Check size={13} strokeWidth={2.6} className="text-ok" /></span>;
  if (st === "sleeping")
    return <span className={box} title="Nothing for 7 days or more"><span style={{borderColor:colour || undefined}} className="h-[8px] w-[8px] rounded-full border-[1.5px] border-muted/40" /></span>;
  return <span className={box} title="idle"><span style={{borderColor:colour || undefined}} className="h-[9px] w-[9px] rounded-full border-2 border-muted/60" /></span>;
}

/** Convenience for the caller that only has the flat list. */
export function useWorkspaceTree(all: WorkspaceRoot[], shown?: WorkspaceRoot[]): TreeRow[] {
  return useMemo(() => buildTree(all, shown), [all, shown]);
}
