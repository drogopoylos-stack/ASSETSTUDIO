// Team: one to-do list with another person. Each task is a prompt with pictures, for either of you.
// You read a task here and send it to an agent in a folder of yours; nothing starts by itself.
import { useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowUp, Check, ChevronDown, ChevronRight, Copy, FolderOpen, FolderPlus, ImagePlus, Loader2, Pencil, Play, Plus, RotateCcw, Trash2, UserPlus, X,
} from "lucide-react";
import { api, type PhoneStatus } from "../api/client";
import type { AgentInfo, WorkspaceRoot } from "../types";
import { AgentMark, agentColor } from "../components/ExplorerAgents";
import { viewImage } from "../components/ImageView";
import { folderAgent, sendSettings } from "../components/sendPrefs";
import { team, useTeam, type TeamBoard, type TeamLink, type TeamTask } from "../components/together";
import { cls, timeAgo } from "../components/ui";
import { useStore } from "../store/useStore";
import { AwaySetup } from "./PhonePane";

const ROUND = "h-8 w-8 rounded-full grid place-items-center text-muted hover:text-text hover:bg-panel2 transition-colors disabled:opacity-40";
const WHITE = "inline-flex items-center justify-center gap-2 rounded-full bg-text text-bg font-semibold hover:opacity-90 transition-opacity disabled:opacity-35 disabled:cursor-not-allowed";
const FIELD = "w-full rounded-2xl bg-panel2 border border-line px-4 outline-none focus:border-muted placeholder:text-muted";
const nameOfAgent = (a: AgentInfo) => (a.id === "claude" ? "Claude" : a.id === "codex" ? "GPT" : a.name);
const folderName = (path: string) => path.replace(/[\\/]+$/, "").split(/[\\/]/).pop() || path;

function useRun() {
  const [busy, setBusy] = useState(false);
  const toast = useStore((s) => s.toast);
  const run = async (job: () => Promise<unknown>) => {
    setBusy(true);
    try { await job(); await useTeam.getState().load(); return true; }
    catch (e) { toast(String((e as Error).message || e), "danger"); return false; }
    finally { setBusy(false); }
  };
  return [busy, run] as const;
}

function Face({ name, size = 34, online }: { name: string; size?: number; online?: boolean }) {
  let h = 0;
  for (const c of name) h = (h * 31 + c.charCodeAt(0)) % 360;
  return (
    <span className="relative shrink-0 grid place-items-center rounded-full font-semibold text-white select-none"
      style={{ width: size, height: size, fontSize: size * 0.42, background: `hsl(${h} 42% 36%)` }} aria-hidden>
      {(name[0] || "?").toUpperCase()}
      {online !== undefined && (
        <span className={cls("absolute -right-0.5 -bottom-0.5 h-3 w-3 rounded-full border-2 border-bg", online ? "bg-ok" : "bg-muted")} />
      )}
    </span>
  );
}

function Dialog({ title, onClose, children, wide }: { title: string; onClose: () => void; children: React.ReactNode; wide?: boolean }) {
  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [onClose]);
  return (
    <div className="fixed inset-0 z-[900] bg-black/70 grid place-items-center p-6" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div role="dialog" aria-modal="true" aria-label={title}
        className={cls("w-full max-h-full overflow-y-auto rounded-3xl border border-line bg-panel p-6 shadow-card", wide ? "max-w-2xl" : "max-w-md")}>
        <div className="flex items-center mb-4">
          <h2 className="text-lg font-semibold flex-1">{title}</h2>
          <button className={ROUND} onClick={onClose} aria-label="Close"><X size={17} /></button>
        </div>
        {children}
      </div>
    </div>
  );
}

// --- meeting ---------------------------------------------------------------------------------------
function NameField() {
  const saved = useTeam((s) => s.state?.name || "");
  const [name, setName] = useState(saved);
  const [, run] = useRun();
  useEffect(() => { if (saved) setName(saved); }, [saved]);
  const save = () => { if (name.trim() && name.trim() !== saved) void run(() => team.rename(name)); };
  return (
    <label className="block">
      <span className="text-sm text-muted">Your name, as the other person sees it</span>
      <input className={cls(FIELD, "h-11 mt-1.5")} value={name} maxLength={40} placeholder="Your name" onChange={(e) => setName(e.target.value)}
        onBlur={save} onKeyDown={(e) => { if (e.key === "Enter") save(); }} />
    </label>
  );
}

/** Two ways to meet: make a code, or paste one. Only the one who makes it needs an address. */
function Connect({ onDone }: { onDone?: () => void }) {
  const st = useTeam((s) => s.state);
  const toast = useStore((s) => s.toast);
  const [busy, run] = useRun();
  const [code, setCode] = useState("");
  const [paste, setPaste] = useState("");
  const [phone, setPhone] = useState<PhoneStatus | null>(null);
  const [setup, setSetup] = useState(false);
  const count = st?.links.length || 0, before = useRef(count);
  // The other person used the code: this is done.
  useEffect(() => {
    if (count > before.current) { setCode(""); onDone?.(); }
    before.current = count;
  }, [count, onDone]);
  useEffect(() => {
    if (!setup) return;
    const look = () => api.phoneStatus().then(setPhone).catch(() => {});
    void look();
    const t = window.setInterval(look, 1500);
    return () => window.clearInterval(t);
  }, [setup]);
  useEffect(() => { if (setup && st?.anywhere) setSetup(false); }, [setup, st?.anywhere]);
  const named = !!st?.name;
  const make = () => run(async () => { setCode((await team.code()).code); });
  const prepare = () => run(async () => {
    setSetup(true);
    const s = await api.phoneStatus();
    setPhone(s.on && s.running ? s : await api.phoneSwitch(true));
  });
  return (
    <div className="space-y-4">
      <NameField />
      <div className={cls("grid gap-4 md:grid-cols-2", !named && "opacity-40 pointer-events-none")} aria-disabled={!named}>
        <div className="rounded-2xl border border-line bg-panel2/40 p-5 flex flex-col gap-3">
          <h3 className="font-semibold">I have a code</h3>
          <p className="text-sm text-muted flex-1">Paste the code that the other person sent you. You need no account.</p>
          <input className={cls(FIELD, "h-11 font-mono text-sm")} value={paste} placeholder="address/XXXX-XXXX-XXXX" aria-label="Code" spellCheck={false}
            onChange={(e) => setPaste(e.target.value)} />
          <button className={cls(WHITE, "h-11")} disabled={busy || !paste.trim()}
            onClick={async () => { if (await run(() => team.join(paste))) setPaste(""); }}>
            {busy && paste ? <Loader2 size={16} className="animate-spin" /> : null} Connect
          </button>
        </div>
        <div className="rounded-2xl border border-line bg-panel2/40 p-5 flex flex-col gap-3">
          <h3 className="font-semibold">Make a code</h3>
          {code ? (
            <>
              <p className="text-sm text-muted">Send it to the other person. It works once, for one day.</p>
              <div className="font-mono text-sm break-all select-all rounded-2xl bg-bg border border-line px-4 py-3 flex-1">{code}</div>
              <button className={cls(WHITE, "h-11")} onClick={() => navigator.clipboard.writeText(code).then(() => toast("Code copied", "ok"))}>
                <Copy size={15} /> Copy the code
              </button>
            </>
          ) : (
            <>
              <p className="text-sm text-muted flex-1">
                {st?.anywhere ? "Send it to the other person. They paste it into their Studio."
                  : "This PC needs an address first. You set it up once, with your own free Cloudflare account. If the other person has one already, let them make the code."}
              </p>
              {st?.anywhere
                ? <button className={cls(WHITE, "h-11")} disabled={busy} onClick={make}>Make a code</button>
                : <button className={cls(WHITE, "h-11")} disabled={busy || setup} onClick={prepare}>Set up the address</button>}
              {st && !st.anywhere && st.address && (
                <button className="text-sm text-muted hover:text-text" disabled={busy} onClick={make}>Make a code for the same Wi-Fi only</button>
              )}
            </>
          )}
        </div>
      </div>
      {setup && phone && (
        <div className="rounded-2xl border border-line p-5 space-y-3">
          <p className="text-sm text-muted">This is the same address as for your phone. The other person reaches only the tasks that you two share.</p>
          <AwaySetup st={phone} busy={busy} setAway={(kind, install) => void run(async () => setPhone(await api.phoneAway(kind, install)))} />
        </div>
      )}
    </div>
  );
}

// --- one task ----------------------------------------------------------------------------------------
function Pictures({ list }: { list: TeamTask["pictures"] }) {
  if (!list.length) return null;
  return (
    <div className="flex flex-wrap gap-2 mt-3">
      {list.map((p) => p.here ? (
        <button key={p.id} className="rounded-xl overflow-hidden border border-line hover:border-muted transition-colors" aria-label="Open the picture"
          onClick={() => { const open = () => { window.open(team.picture(p.id)); }; viewImage({ src: team.picture(p.id), name: "Picture", onOpen: open, onReveal: open }); }}>
          <img src={team.picture(p.id)} alt="" loading="lazy" className="h-28 max-w-[220px] object-cover" />
        </button>
      ) : (
        <span key={p.id} className="h-28 w-28 rounded-xl border border-line grid place-items-center text-muted"><Loader2 size={16} className="animate-spin" /></span>
      ))}
    </div>
  );
}

function Task({ t, link, showBoard, onRun }: { t: TeamTask; link: TeamLink; showBoard: boolean; onRun: (t: TeamTask) => void }) {
  const [, run] = useRun();
  const [edit, setEdit] = useState<string | null>(null);
  const [all, setAll] = useState(false);
  const openIn = useStore((s) => s.openInWorkspace);
  const done = t.state === "done", board = link.boards.find((b) => b.id === t.board);
  const long = t.text.length > 420 || t.text.split("\n").length > 8;
  const change = (c: Parameters<typeof team.task>[2]) => run(() => team.task(link.id, t.id, c));
  return (
    <article className={cls("group rounded-2xl border bg-panel p-4 transition-colors", t.fresh ? "border-brand/60" : "border-line")}>
      <div className="flex gap-3">
        <button role="checkbox" aria-checked={done} aria-label={done ? "Open it again" : "Mark as done"} disabled={link.ended}
          onClick={() => change({ state: done ? "open" : "done" })}
          className={cls("mt-0.5 h-5 w-5 shrink-0 rounded-full border-2 grid place-items-center transition-colors",
            done ? "bg-ok border-ok text-bg" : "border-muted/60 hover:border-ok text-transparent hover:text-ok")}>
          <Check size={12} strokeWidth={3.5} />
        </button>
        <div className="flex-1 min-w-0">
          {edit === null ? (
            <>
              {t.text && (
                <div className={cls("whitespace-pre-wrap break-words text-[15px] leading-relaxed", done && "text-muted line-through decoration-muted/50", long && !all && "line-clamp-6")}>
                  {t.text}
                </div>
              )}
              {long && <button className="text-sm text-muted hover:text-text mt-1" onClick={() => setAll(!all)}>{all ? "Show less" : "Show all"}</button>}
            </>
          ) : (
            <>
              <textarea autoFocus className={cls(FIELD, "py-3 min-h-[120px] text-[15px]")} value={edit} onChange={(e) => setEdit(e.target.value)} aria-label="Text of the task" />
              <div className="flex gap-2 mt-2">
                <button className={cls(WHITE, "h-9 px-4 text-sm")} onClick={async () => { if (await change({ text: edit })) setEdit(null); }}>Save</button>
                <button className="text-sm text-muted hover:text-text px-2" onClick={() => setEdit(null)}>Cancel</button>
              </div>
            </>
          )}
          <Pictures list={t.pictures} />
          <div className="flex flex-wrap items-center gap-x-2.5 gap-y-2 mt-3 text-xs text-muted">
            {t.state === "doing" && (
              <span className="inline-flex items-center gap-1.5 text-warn"><Play size={11} className="fill-current" />{t.agent ? `Sent to ${t.agent}` : "In work"}</span>
            )}
            {showBoard && board && <span className="chip">{board.name}</span>}
            <span>{t.mine ? "You" : link.name} · {timeAgo(t.at)}</span>
            {!t.sent && <span className="text-warn">Waits for {link.name}'s PC</span>}
            <span className="ml-auto flex items-center gap-0.5">
              {!link.ended && (
                <span className="flex opacity-0 group-hover:opacity-100 focus-within:opacity-100 transition-opacity">
                  {t.state === "doing" && <button className={ROUND} title="Put it back on the list" aria-label="Put it back on the list" onClick={() => change({ state: "open" })}><RotateCcw size={14} /></button>}
                  <button className={ROUND} title="Copy the text" aria-label="Copy the text" onClick={() => void navigator.clipboard.writeText(t.text)}><Copy size={14} /></button>
                  <button className={ROUND} title="Edit" aria-label="Edit" onClick={() => setEdit(t.text)}><Pencil size={14} /></button>
                  <button className={ROUND} title="Delete for both" aria-label="Delete for both"
                    onClick={() => { if (window.confirm(`Delete this task for you and ${link.name}?`)) void change({ gone: true }); }}><Trash2 size={14} /></button>
                </span>
              )}
              {t.run?.path && <button className="h-8 px-3 rounded-full border border-line text-text hover:bg-panel2" onClick={() => openIn(t.run!.path)}>Open chat</button>}
              {t.forMe && t.state === "open" && !link.ended && (
                <button className={cls(WHITE, "h-8 px-3.5 text-[13px]")} onClick={() => onRun(t)}><Play size={12} className="fill-current" /> Send to agent</button>
              )}
            </span>
          </div>
        </div>
      </div>
    </article>
  );
}

/** Which folder, which agent. The text can still be changed: the agent does what stands here. */
function RunDialog({ t, link, onClose }: { t: TeamTask; link: TeamLink; onClose: () => void }) {
  const toast = useStore((s) => s.toast), openIn = useStore((s) => s.openInWorkspace);
  const [busyThere, setBusyThere] = useState(false);
  const [busy, run] = useRun();
  const [roots, setRoots] = useState<WorkspaceRoot[] | null>(null);
  const [agents, setAgents] = useState<AgentInfo[]>([]);
  const [find, setFind] = useState("");
  const [path, setPath] = useState((t.board ? link.boards.find((b) => b.id === t.board)?.folder : link.folder) || "");
  const [agent, setAgent] = useState("");
  const [fresh, setFresh] = useState(false);
  const [text, setText] = useState(t.text);
  useEffect(() => {
    api.wsRoots().then(setRoots).catch(() => setRoots([]));
    api.missionAgents().then((r) => setAgents(r.agents.filter((a) => a.available && a.streams))).catch(() => {});
  }, []);
  const root = roots?.find((r) => r.path.toLowerCase() === path.toLowerCase());
  const rootId = root?.id || "";
  useEffect(() => { if (rootId) setAgent((a) => a || folderAgent(rootId)); }, [rootId]);
  const picked = agents.find((a) => a.id === agent) || agents[0];
  const feed = root && picked ? (picked.id === "claude" ? root.id : `${picked.id}--${root.id}`) : "";
  useEffect(() => {
    setBusyThere(false);
    if (!feed) return;
    let live = true;
    const look = () => api.sessionSending(feed).then((r) => { if (live) setBusyThere(r.sending); }).catch(() => {});
    void look();
    const t = window.setInterval(look, 2500);
    return () => { live = false; window.clearInterval(t); };
  }, [feed]);
  const list = (roots || []).filter((r) => (r.name + " " + r.path).toLowerCase().includes(find.trim().toLowerCase()));
  const send = () => run(async () => {
    if (!root || !picked) return;
    const { pictures } = await team.prepare(link.id, t.id, root.path);
    const s = sendSettings(root.id, picked.id);
    const r = await api.sessionSend(root.id, { message: text.trim() || "Look at the pictures.", ...s, fork: false, agent: picked.id, path: root.path,
      images: pictures, new_session: fresh && !busyThere });
    if (!r.ok) throw new Error(r.error || "The agent did not take it.");
    await team.started(link.id, t.id, { path: root.path, id: root.id, agent: picked.id, label: nameOfAgent(picked) });
    toast(`Sent to ${nameOfAgent(picked)} in ${root.name}`, "ok");
    onClose();
  });
  return (
    <Dialog title="Send to an agent" onClose={onClose} wide>
      <textarea className={cls(FIELD, "py-3 min-h-[96px] max-h-[32vh] text-[15px]")} value={text} onChange={(e) => setText(e.target.value)} aria-label="Prompt" />
      {!t.mine && <p className="text-xs text-muted mt-1.5">{link.name} wrote this. Read it first: the agent does it on your PC, with your settings.</p>}
      <div className="flex items-center gap-3 mt-5 mb-2">
        <h3 className="text-sm font-semibold flex-1">Workspace</h3>
        <input className="h-9 w-56 rounded-full bg-panel2 border border-line px-4 text-sm outline-none focus:border-muted" value={find} placeholder="Search" aria-label="Search workspaces" onChange={(e) => setFind(e.target.value)} />
      </div>
      <div className="h-52 overflow-y-auto rounded-2xl border border-line p-1.5" role="listbox" aria-label="Workspaces">
        {!roots && <div className="h-full grid place-items-center text-muted"><Loader2 size={16} className="animate-spin" /></div>}
        {[...list].sort((a, b) => Number(b === root) - Number(a === root)).map((r) => (
          <button key={r.path} role="option" aria-selected={r === root} onClick={() => setPath(r.path)}
            className={cls("w-full flex items-center gap-3 rounded-xl px-3 py-2 text-left", r === root ? "bg-panel2" : "hover:bg-panel2/60")}>
            <span className="flex-1 min-w-0"><span className="block text-sm truncate">{r.name}</span><span className="block text-xs text-muted truncate">{r.path}</span></span>
            {r === root && <Check size={16} />}
          </button>
        ))}
        {roots && !list.length && <p className="p-3 text-sm text-muted">No workspace with this name.</p>}
      </div>
      <h3 className="text-sm font-semibold mt-5 mb-2">Agent</h3>
      <div className="flex flex-wrap gap-2">
        {agents.map((a) => (
          <button key={a.id} aria-pressed={a === picked} onClick={() => setAgent(a.id)}
            className={cls("h-10 px-4 rounded-full border inline-flex items-center gap-2 text-sm", a === picked ? "border-text bg-panel2" : "border-line hover:bg-panel2")}>
            <AgentMark id={a.id} color={agentColor(a.id, a.color)} size={15} />{nameOfAgent(a)}
          </button>
        ))}
      </div>
      <div className="flex flex-wrap items-center gap-3 mt-6">
        <label className={cls("flex items-center gap-2 text-sm flex-1", busyThere ? "text-muted" : "cursor-pointer")}>
          <input type="checkbox" checked={fresh && !busyThere} disabled={busyThere} onChange={(e) => setFresh(e.target.checked)} />
          {busyThere ? "It works there now, and gets this in the same chat." : "Start a new chat"}
        </label>
        {root && <button className="h-11 px-4 text-sm text-muted hover:text-text" onClick={() => openIn(root.path)}>Open workspace</button>}
        <button className={cls(WHITE, "h-11 px-6")} disabled={busy || !root || !picked} onClick={send}>
          {busy ? <Loader2 size={16} className="animate-spin" /> : <Play size={14} className="fill-current" />} Send
        </button>
      </div>
    </Dialog>
  );
}

// --- writing a task ------------------------------------------------------------------------------------
function Composer({ link, board }: { link: TeamLink; board: string }) {
  const [text, setText] = useState("");
  const [forMe, setForMe] = useState(false);
  const [where, setWhere] = useState(board);
  const [pics, setPics] = useState<string[]>([]);
  const [adding, setAdding] = useState(0);
  const [over, setOver] = useState(false);
  const [busy, run] = useRun();
  const toast = useStore((s) => s.toast);
  const file = useRef<HTMLInputElement>(null), box = useRef<HTMLTextAreaElement>(null);
  useEffect(() => setWhere(board), [board]);
  useEffect(() => {
    const b = box.current;
    if (b) { b.style.height = "auto"; b.style.height = Math.min(b.scrollHeight, 320) + "px"; }
  }, [text]);
  const add = async (files: Iterable<File>) => {
    for (const f of [...files].filter((x) => x.type.startsWith("image/")).slice(0, 12 - pics.length)) {
      setAdding((n) => n + 1);
      try { const id = await team.addPicture(f); setPics((p) => (p.includes(id) ? p : [...p, id])); }
      catch (e) { toast(String((e as Error).message || e), "danger"); }
      setAdding((n) => n - 1);
    }
  };
  const ready = (!!text.trim() || !!pics.length) && !adding && !busy;
  const send = async () => {
    if (!ready) return;
    if (await run(() => team.task(link.id, "", { text: text.trim(), pictures: pics, board: where, for_me: forMe }))) { setText(""); setPics([]); box.current?.focus(); }
  };
  return (
    <div className={cls("rounded-3xl border bg-panel p-3 transition-colors", over ? "border-brand" : "border-line focus-within:border-muted/70")}
      onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)}
      onDrop={(e) => { e.preventDefault(); setOver(false); void add(e.dataTransfer.files); }}>
      {(!!pics.length || !!adding) && (
        <div className="flex flex-wrap gap-2 px-1.5 pt-1 pb-2">
          {pics.map((p) => (
            <span key={p} className="relative">
              <img src={team.picture(p)} alt="" className="h-20 max-w-[160px] rounded-xl object-cover border border-line" />
              <button className="absolute top-1 right-1 h-6 w-6 rounded-full bg-black/80 text-white grid place-items-center" aria-label="Remove the picture"
                onClick={() => setPics((x) => x.filter((i) => i !== p))}><X size={13} /></button>
            </span>
          ))}
          {!!adding && <span className="h-20 w-20 rounded-xl border border-line grid place-items-center text-muted"><Loader2 size={16} className="animate-spin" /></span>}
        </div>
      )}
      <textarea ref={box} rows={2} value={text} aria-label="New task" className="w-full resize-none bg-transparent outline-none px-2 py-1.5 text-[15px] leading-relaxed placeholder:text-muted"
        placeholder={forMe ? "Write a task for yourself" : `Write a task for ${link.name}. Paste or drop pictures here.`}
        onChange={(e) => setText(e.target.value)}
        onPaste={(e) => { const f = [...e.clipboardData.files]; if (f.length) { e.preventDefault(); void add(f); } }}
        onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); void send(); } }} />
      <div className="flex flex-wrap items-center gap-2 pt-1">
        <button className={cls(ROUND, "h-10 w-10 bg-panel2")} title="Add pictures" aria-label="Add pictures" onClick={() => file.current?.click()}><ImagePlus size={17} /></button>
        <input ref={file} type="file" accept="image/*" multiple hidden onChange={(e) => { void add([...(e.target.files || [])]); e.target.value = ""; }} />
        <div className="h-10 p-1 rounded-full bg-panel2 flex" role="group" aria-label="Who does it">
          {([[false, link.name], [true, "Me"]] as const).map(([v, name]) => (
            <button key={name + v} aria-pressed={forMe === v} onClick={() => setForMe(v)}
              className={cls("px-3.5 rounded-full text-sm max-w-[160px] truncate", forMe === v ? "bg-line text-text font-medium" : "text-muted hover:text-text")}>{v ? name : `For ${name}`}</button>
          ))}
        </div>
        {!!link.boards.length && (
          <span className="relative">
            <select className="h-10 rounded-full bg-panel2 pl-4 pr-9 text-sm appearance-none outline-none max-w-[220px]" value={where} aria-label="Project" onChange={(e) => setWhere(e.target.value)}>
              <option value="">No project</option>
              {link.boards.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}
            </select>
            <ChevronDown size={14} className="absolute right-3.5 top-3 text-muted pointer-events-none" />
          </span>
        )}
        <span className="flex-1" />
        <button className={cls(WHITE, "h-10 w-10")} disabled={!ready} aria-label="Add the task" onClick={() => void send()}>
          {busy ? <Loader2 size={17} className="animate-spin" /> : <ArrowUp size={18} strokeWidth={2.5} />}
        </button>
      </div>
    </div>
  );
}

function FolderDialog({ link, board, onClose }: { link: TeamLink; board: TeamBoard | null; onClose: () => void }) {
  const [busy, run] = useRun();
  const [name, setName] = useState(board?.name || "");
  const [folder, setFolder] = useState(board?.folder || "");
  const [roots, setRoots] = useState<WorkspaceRoot[]>([]);
  useEffect(() => { api.wsRoots().then(setRoots).catch(() => {}); }, []);
  const save = async () => { if (await run(() => team.board(link.id, board?.id || "", { name, folder }))) onClose(); };
  return (
    <Dialog title={board ? "Project" : "New project"} onClose={onClose}>
      <label className="block"><span className="text-sm text-muted">Name, the same for both of you</span>
        <input autoFocus className={cls(FIELD, "h-11 mt-1.5")} value={name} maxLength={80} onChange={(e) => setName(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") void save(); }} />
      </label>
      <label className="block mt-4"><span className="text-sm text-muted">Folder on this PC. {link.name} does not see it and chooses their own.</span>
        <select className={cls(FIELD, "h-11 mt-1.5")} value={folder} onChange={(e) => {
          setFolder(e.target.value);
          if (!name.trim() && e.target.value) setName(roots.find((r) => r.path === e.target.value)?.name || folderName(e.target.value));
        }}>
          <option value="">Choose later</option>
          {folder && !roots.some((r) => r.path === folder) && <option value={folder}>{folder}</option>}
          {roots.map((r) => <option key={r.path} value={r.path}>{r.name} — {r.path}</option>)}
        </select>
      </label>
      <div className="flex items-center mt-6">
        {board && <button className="text-sm text-danger hover:underline" disabled={busy} onClick={async () => {
          if (window.confirm(`Remove the project "${board.name}" for both of you? Its tasks stay in the list, without a project.`)
            && await run(() => team.board(link.id, board.id, { gone: true }))) onClose();
        }}>Remove project</button>}
        <span className="flex-1" />
        <button className={cls(WHITE, "h-11 px-6")} disabled={busy || !name.trim()} onClick={save}>Save</button>
      </div>
    </Dialog>
  );
}

// --- the page ----------------------------------------------------------------------------------------------
function Column({ title, tasks, empty, ...rest }: { title: string; tasks: TeamTask[]; empty: string; link: TeamLink; showBoard: boolean; onRun: (t: TeamTask) => void }) {
  return (
    <section className="min-w-0">
      <h2 className="flex items-center gap-2 text-sm font-semibold mb-3 px-1">{title}<span className="text-muted font-normal tabular-nums">{tasks.length}</span></h2>
      <div className="space-y-3">
        {tasks.map((t) => <Task key={t.id} t={t} {...rest} />)}
        {!tasks.length && <p className="rounded-2xl border border-dashed border-line px-5 py-8 text-center text-sm text-muted">{empty}</p>}
      </div>
    </section>
  );
}

export default function Team() {
  const { state, error, load } = useTeam();
  const [linkId, setLinkId] = useState(() => localStorage.getItem("team-link") || "");
  const [board, setBoard] = useState("*");
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<TeamBoard | null | undefined>(undefined);
  const [runTask, setRunTask] = useState<TeamTask | null>(null);
  const [showDone, setShowDone] = useState(false);
  const [, run] = useRun();
  useEffect(() => { void load(); }, [load]);
  const link = state?.links.find((l) => l.id === linkId) || state?.links[0];
  const lid = link?.id || "";
  const fresh = link?.tasks.some((t) => t.fresh);
  // Looked at for three seconds = seen. The blue edge stays that long.
  useEffect(() => {
    if (!lid || !fresh) return;
    const t = window.setTimeout(() => { if (document.hasFocus()) void team.seen(lid).then(load).catch(() => {}); }, 3000);
    return () => window.clearTimeout(t);
  }, [lid, fresh, load, state]);
  const boards = link?.boards || [];
  const current = boards.find((b) => b.id === board);
  const at = board === "*" || current || board === "" ? board : "*";
  const shown = useMemo(() => {
    const known = new Set(boards.map((b) => b.id));
    return (link?.tasks || []).filter((t) => at === "*" || (known.has(t.board) ? t.board : "") === at);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [link, at]);

  if (!state) return <div className="h-full grid place-items-center text-muted text-sm">{error || <Loader2 size={18} className="animate-spin" />}</div>;
  if (!link) {
    return (
      <div className="h-full overflow-y-auto grid place-items-center p-8">
        <div className="w-full max-w-3xl">
          <h1 className="text-3xl font-bold tracking-tight">Work together</h1>
          <p className="text-muted mt-2 mb-8 max-w-xl leading-relaxed">
            Share a to-do list with another person who has the Studio. Send a prompt with pictures, and they give it to an agent in a folder on their PC. They can send tasks to you in the same way.
          </p>
          <Connect />
        </div>
      </div>
    );
  }
  const open = shown.filter((t) => t.state !== "done"), done = shown.filter((t) => t.state === "done");
  const count = (id: string) => link.tasks.filter((t) => t.state !== "done" && (id === "*" || t.board === id)).length;
  const place = (id: string, name: string, b?: TeamBoard) => (
    <div key={id} className={cls("group relative rounded-xl", at === id ? "bg-panel2" : "hover:bg-panel2/50")}>
      <button className="w-full flex items-center gap-2 px-3 py-2 text-left text-sm" aria-current={at === id} onClick={() => setBoard(id)}>
        <span className="flex-1 min-w-0"><span className="block truncate">{name}</span>
          {b && <span className="block text-xs text-muted truncate">{b.folder ? folderName(b.folder) : "No folder yet"}</span>}</span>
        <span className={cls("text-xs text-muted tabular-nums", b && !link.ended && "group-hover:opacity-0")}>{count(id) || ""}</span>
      </button>
      {b && !link.ended && <button className={cls(ROUND, "h-7 w-7 absolute right-1.5 top-1/2 -translate-y-1/2 opacity-0 group-hover:opacity-100 focus:opacity-100")} aria-label={`Change ${name}`} onClick={() => setEditing(b)}><Pencil size={13} /></button>}
    </div>
  );
  const common = { link, showBoard: at === "*", onRun: setRunTask };
  return (
    <div className="h-full flex min-h-0">
      <aside className="bg-panel w-64 shrink-0 border-r border-line flex flex-col min-h-0 p-3">
        <div className="space-y-1">
          {state.links.map((l) => {
            const news = l.tasks.filter((t) => t.fresh && t.forMe).length;
            return (
              <button key={l.id} aria-current={l === link} onClick={() => { setLinkId(l.id); setBoard("*"); localStorage.setItem("team-link", l.id); }}
                className={cls("w-full flex items-center gap-3 rounded-2xl px-2.5 py-2 text-left", l === link ? "bg-panel2" : "hover:bg-panel2/50")}>
                <Face name={l.name} online={l.online} />
                <span className="flex-1 min-w-0"><span className="block font-semibold truncate">{l.name}</span>
                  <span className="block text-xs text-muted">{l.ended ? "Not connected any more" : l.online ? "Online" : "Offline"}</span></span>
                {!!news && <span className="min-w-[20px] h-5 px-1.5 rounded-full bg-brand-600 text-white text-xs grid place-items-center">{news}</span>}
              </button>
            );
          })}
        </div>
        <div className="flex items-center mt-5 mb-1 pl-3"><span className="flex-1 text-xs text-muted">Projects</span>
          {!link.ended && <button className={cls(ROUND, "h-7 w-7")} title="New project" aria-label="New project" onClick={() => setEditing(null)}><Plus size={15} /></button>}</div>
        <div className="flex-1 min-h-0 overflow-y-auto space-y-0.5">
          {place("*", "All tasks")}
          {boards.map((b) => place(b.id, b.name, b))}
          {!!boards.length && place("", "No project")}
          {!boards.length && !link.ended && (
            <button className="w-full flex items-center gap-2 rounded-xl px-3 py-2 text-sm text-muted hover:text-text hover:bg-panel2/50" onClick={() => setEditing(null)}><FolderPlus size={15} /> Share a project</button>
          )}
        </div>
        <button className="mt-2 flex items-center gap-2 rounded-xl px-3 py-2.5 text-sm text-muted hover:text-text hover:bg-panel2" onClick={() => setAdding(true)}><UserPlus size={15} /> Connect a person</button>
      </aside>

      <div className="flex-1 min-w-0 overflow-y-auto">
        <div className="max-w-6xl mx-auto px-6 py-6">
          <header className="flex flex-wrap items-center gap-3 mb-5">
            <h1 className="text-2xl font-bold tracking-tight truncate">{current?.name || (at === "" ? "No project" : "All tasks")}</h1>
            {current && (
              <button className="h-8 px-3 rounded-full border border-line text-xs text-muted hover:text-text hover:bg-panel2 inline-flex items-center gap-1.5 max-w-[340px]"
                title={current.folder || "Choose the folder of this project on your PC"} onClick={() => setEditing(current)}>
                <FolderOpen size={13} className="shrink-0" /><span className="truncate">{current.folder ? folderName(current.folder) : "Choose your folder"}</span>
              </button>
            )}
            <span className="flex-1" />
            <button className="text-xs text-muted hover:text-danger" onClick={() => {
              if (window.confirm(link.ended ? `Remove the list with ${link.name} from this PC?` : `End the connection with ${link.name}? The list is removed from this PC. ${link.name} keeps a copy.`))
                void run(() => team.remove(link.id));
            }}>{link.ended ? "Remove this list" : `Disconnect ${link.name}`}</button>
          </header>
          {link.ended ? <p className="rounded-2xl border border-line bg-panel px-5 py-4 text-sm">{link.name} ended this connection. You can still read the list.</p>
            : <Composer key={link.id} link={link} board={at === "*" ? "" : at} />}
          <div className="grid gap-6 lg:grid-cols-2 mt-7">
            <Column title="For you" tasks={open.filter((t) => t.forMe)} empty={`Nothing to do. Tasks from ${link.name} arrive here.`} {...common} />
            <Column title={`For ${link.name}`} tasks={open.filter((t) => !t.forMe)} empty={`Write a task above. ${link.name} gets it at once.`} {...common} />
          </div>
          {!!done.length && (
            <div className="mt-8">
              <button className="flex items-center gap-1.5 text-sm text-muted hover:text-text mb-3" aria-expanded={showDone} onClick={() => setShowDone(!showDone)}>
                {showDone ? <ChevronDown size={15} /> : <ChevronRight size={15} />} Done <span className="tabular-nums">{done.length}</span>
              </button>
              {showDone && <div className="grid gap-3 lg:grid-cols-2 items-start">{done.map((t) => <Task key={t.id} t={t} {...common} />)}</div>}
            </div>
          )}
        </div>
      </div>
      {adding && <Dialog title="Connect a person" onClose={() => setAdding(false)} wide><Connect onDone={() => setAdding(false)} /></Dialog>}
      {editing !== undefined && <FolderDialog link={link} board={editing} onClose={() => setEditing(undefined)} />}
      {runTask && <RunDialog t={runTask} link={link} onClose={() => setRunTask(null)} />}
    </div>
  );
}
