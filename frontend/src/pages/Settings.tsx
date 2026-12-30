import { useEffect, useMemo, useState } from "react";
import {
  Boxes,
  Check,
  DollarSign,
  KeyRound,
  ListChecks,
  Palette,
  Puzzle,
  RefreshCw,
  Save,
  Server,
  Settings as SettingsIcon,
  SlidersHorizontal,
  Smartphone,
  SquareTerminal,
  Terminal,
  Trash2,
  Wand2,
} from "lucide-react";
import { api } from "../api/client";
import CostPanel from "../components/CostPanel";
import PhonePane from "./PhonePane";
import { SkillsBrowser, SkillsTransfer, useSkills } from "../components/SkillsBrowser";
import { settingSlug } from "../components/ui";
import { FEED_DETAILS, detailSummary } from "../components/feedDetail";
import AgentTerminal from "../components/AgentTerminal";
import { ClaudeAccountsCard } from "../components/ClaudeAccounts";
import { CodexAccountCard } from "../components/CodexPanel";
import { LookSwitcher } from "../components/LookSwitcher";
import { BarEditorBody } from "../components/StatusBar";
import { useStore } from "../store/useStore";
import type { KeyInfo } from "../types";
import { Empty, Section, Spinner, cls } from "../components/ui";
import { THEMES } from "../theme";
import { ClaudeAccountSection, PluginsSection } from "./SettingsPanes";

// ---------------------------------------------------------------------------
// helpers
// ---------------------------------------------------------------------------
const toast = (m: string, k: "info" | "ok" | "warn" | "danger" = "info") =>
  useStore.getState().toast(m, k);

// ---------------------------------------------------------------------------
// 1) API keys
// ---------------------------------------------------------------------------
function ApiKeysSection() {
  const [backend, setBackend] = useState("");
  const [keys, setKeys] = useState<KeyInfo[]>([]);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  async function load() {
    try {
      const r = await api.keys();
      setBackend(r.backend);
      setKeys(r.keys);
    } catch (e: any) {
      toast(`Failed to load keys: ${e.message}`, "danger");
    } finally {
      setLoading(false);
    }
  }
  useEffect(() => {
    load();
  }, []);

  async function save(name: string) {
    const value = drafts[name] ?? "";
    if (!value) {
      toast("Enter a value first", "warn");
      return;
    }
    setBusy(name);
    try {
      await api.setKey(name, value);
      setDrafts((d) => ({ ...d, [name]: "" }));
      toast(`Saved ${name}`, "ok");
      await load();
    } catch (e: any) {
      toast(`Save failed: ${e.message}`, "danger");
    } finally {
      setBusy(null);
    }
  }

  async function remove(name: string) {
    setBusy(name);
    try {
      await api.deleteKey(name);
      toast(`Removed ${name}`, "ok");
      await load();
    } catch (e: any) {
      toast(`Remove failed: ${e.message}`, "danger");
    } finally {
      setBusy(null);
    }
  }

  return (
    <Section
      title="API keys"
      desc="Anthropic and OpenAI keys, for use without a subscription sign-in. Stored locally via the keychain backend."
      right={
        <span className="chip">
          <Server size={12} /> {backend || "—"}
        </span>
      }
    >
      {loading ? (
        <div className="py-8 flex justify-center">
          <Spinner />
        </div>
      ) : keys.length === 0 ? (
        <Empty icon={<KeyRound size={24} />} label="No key slots advertised by providers" />
      ) : (
        <div className="space-y-3">
          {keys.map((k) => (
            <div key={k.name} className="flex flex-col sm:flex-row sm:items-end gap-2">
              <div className="flex-1 min-w-0">
                <label className="label flex items-center gap-1.5">
                  <KeyRound size={12} />
                  {k.label}
                  {k.present ? (
                    <span className="chip text-ok ml-1">
                      <Check size={11} /> set
                    </span>
                  ) : (
                    <span className="chip text-warn ml-1">not set</span>
                  )}
                  <span className="text-[10px] text-muted ml-auto">{k.name}</span>
                </label>
                <input
                  className="input font-mono"
                  type="password"
                  autoComplete="off"
                  placeholder={k.present ? "•••• set — type to replace" : "paste secret…"}
                  value={drafts[k.name] ?? ""}
                  onChange={(e) => setDrafts((d) => ({ ...d, [k.name]: e.target.value }))}
                  onKeyDown={(e) => e.key === "Enter" && save(k.name)}
                />
              </div>
              <div className="flex gap-2">
                <button className="btn-primary" disabled={busy === k.name} onClick={() => save(k.name)}>
                  {busy === k.name ? <Spinner size={14} /> : <Save size={15} />} Save
                </button>
                <button
                  className="btn text-danger"
                  disabled={busy === k.name || !k.present}
                  onClick={() => remove(k.name)}
                  title="Remove key"
                >
                  <Trash2 size={15} />
                </button>
              </div>
            </div>
          ))}
        </div>
      )}
    </Section>
  );
}

const GUARD_NEXT: Record<string, string> = {
  compact: "compacting now", early: "watching", small: "small, nothing to do", done: "compacted",
  too_late: "cache already cold", busy: "working", short_ttl: "5-minute cache, left alone",
  no_request_seen: "no request seen yet", off: "guard off", other_engine: "other engine",
  background: "agents still running", gone: "stopped",
};
const COMPACT_WINDOWS: { v: number; l: string }[] = [
  { v: 0, l: "CLI default (about 967k on a 1M window)" },
  { v: 600000, l: "600k tokens" }, { v: 400000, l: "400k tokens" }, { v: 300000, l: "300k tokens" },
];

function CacheGuardSection() {
  const [guard, setGuard] = useState(true);
  const [shrink, setShrink] = useState(true);
  const [win, setWin] = useState(0);
  const [st, setSt] = useState<Awaited<ReturnType<typeof api.cacheGuardStatus>> | null>(null);
  const [saved, setSaved] = useState("");
  useEffect(() => {
    api.settings().then((s) => {
      setGuard(s?.cc_cache_guard !== false);
      setShrink(s?.cc_image_shrink !== false);
      setWin(Number(s?.cc_compact_window || 0));
    }).catch(() => {});
    const read = () => api.cacheGuardStatus().then(setSt).catch(() => {});
    read();
    const t = window.setInterval(read, 15000);
    return () => window.clearInterval(t);
  }, []);
  function save(patch: any, note: string) {
    api.updateSettings(patch).then(() => {
      setSaved(note);
      window.setTimeout(() => setSaved(""), 2600);
    }).catch(() => {});
  }
  const mins = (s: number | null) => (s == null ? "—" : Math.max(0, Math.round(s / 60)) + " min");
  const kTok = (n: number) => (n >= 1000 ? Math.round(n / 1000) + "k" : String(n));
  return (
    <Section title="Prompt cache"
      desc="A session's cache lives one hour after its last request. When it is lost, the next turn writes the whole conversation again at the write price.">
      <label className="flex items-start gap-2 cursor-pointer select-none">
        <input type="checkbox" className="mt-0.5" checked={guard}
          onChange={(e) => { setGuard(e.target.checked); save({ cc_cache_guard: e.target.checked },
            e.target.checked ? "Cache guard on." : "Cache guard off — an idle session's cache is left to expire."); }} />
        <span>
          <span className="text-sm">Cache guard</span>
          <span className="block text-xs text-muted mt-0.5 max-w-xl">
            A session that holds more than 150k tokens and has been idle for 50 minutes is compacted
            while its cache is still warm. A compaction reads the cache; it does not write it. The
            next message then writes about 30k–50k tokens instead of the whole conversation — on an
            800k-token session, <b className="text-text/80">under $1 instead of about $6.50</b>. A warm
            session also resumes on the CLI build it started on, because a new build writes the whole
            cache again. The cost: after an hour's pause, the session continues from a summary. On
            by default.
          </span>
        </span>
      </label>
      <label className="flex items-start gap-2 cursor-pointer select-none mt-4">
        <input type="checkbox" className="mt-0.5" checked={shrink}
          onChange={(e) => { setShrink(e.target.checked); save({ cc_image_shrink: e.target.checked },
            e.target.checked ? "Screenshots are re-encoded before a session reads them."
                             : "Screenshots are read as they are."); }} />
        <span>
          <span className="text-sm">Smaller screenshots</span>
          <span className="block text-xs text-muted mt-0.5 max-w-xl">
            An image a session reads is re-encoded as WebP at quality 90 with the same pixels, so the
            model sees the same picture at the same token cost. When the images in a conversation pass
            about 25 MB, Claude Code removes the oldest ones, and that edit makes the whole
            conversation be written again. Half the bytes means half as many of those. Sessions in
            bypass-permissions mode only; never where a Read deny rule exists. On by default.
          </span>
        </span>
      </label>
      <div className="mt-4 ml-6">
        <span className="text-sm">Compact at</span>
        <span className="block text-xs text-muted mt-0.5 max-w-xl">
          Each request reads the whole conversation from the cache: 800k tokens cost about $0.16 a
          request on Opus 5.5, 200k about $0.04. A smaller window keeps every request and every
          lost cache cheaper, and the agent remembers less detail after each compaction. Applies to
          sessions started after the change. Default is 400k: measured on this machine, the tokens
          above it are 99.9% in the ten per cent of calls that carry the most context, so it trims
          the tail without touching ordinary requests. A conversation started with “1M context”
          in the chat box is not capped: it runs the whole 1M window.
        </span>
        <select className="input !py-1 text-xs !w-auto mt-2" value={win}
          onChange={(e) => { const v = Number(e.target.value); setWin(v);
            save({ cc_compact_window: v }, v ? "New sessions compact at " + kTok(v) + " tokens." : "New sessions compact where Claude Code decides."); }}>
          {COMPACT_WINDOWS.map((o) => <option key={o.v} value={o.v}>{o.l}</option>)}
        </select>
      </div>
      {!!st && st.sessions.length > 0 && (
        <table className="mt-4 text-xs w-full max-w-2xl">
          <thead className="text-muted text-left">
            <tr><th className="font-normal pb-1">Session</th><th className="font-normal">Cached</th>
              <th className="font-normal">Idle</th><th className="font-normal">Expires in</th>
              <th className="font-normal">Guard</th></tr>
          </thead>
          <tbody>
            {st.sessions.map((s) => (
              <tr key={s.project} className="border-t border-line/40">
                <td className="py-1 pr-3 truncate max-w-[16rem]" title={s.project}>{s.project}</td>
                <td className="pr-3">{s.ctx_tokens ? kTok(s.ctx_tokens) : "—"}</td>
                <td className="pr-3">{mins(s.idle_s)}</td>
                <td className="pr-3">{s.cache_ttl_s ? mins(s.expires_in_s) : "—"}</td>
                <td>{GUARD_NEXT[s.next] || s.next}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {saved && <p className="text-[11px] text-ok mt-2">{saved}</p>}
    </Section>
  );
}

// Agent spend, the same panel the Dashboard carries: what it cost, what it bought, what stops it.
function CostSection() {
  const [spend, setSpend] = useState<Awaited<ReturnType<typeof api.agentSpend>> | null>(null);
  const load = () => { api.agentSpend().then(setSpend).catch(() => {}); };
  useEffect(load, []);
  return (
    <Section title="Cost" desc="What the agents have cost, and the cap and budgets that stop them.">
      <CostPanel spend={spend} onChanged={load} />
    </Section>
  );
}

// ---------------------------------------------------------------------------
// page
// ---------------------------------------------------------------------------
// Local is the default and stays that way: private, offline, no key. Groq exists for a PC whose
// GPU is busy or small — local Whisper wants ~3GB of VRAM.
function VoiceEngineSection() {
  const [engine, setEngine] = useState("local");
  const [hasKey, setHasKey] = useState(false);
  const [keyInput, setKeyInput] = useState("");
  const [task, setTask] = useState("translate");
  const [lang, setLang] = useState("en");
  const [saved, setSaved] = useState("");
  const note = (m: string) => { setSaved(m); window.setTimeout(() => setSaved(""), 3000); };
  function refresh() {
    api.voiceStatus().then((s) => {
      setEngine((s.engine || "local").toLowerCase());
      setHasKey(!!s.groq_key);
      setTask(s.task || "translate");
      setLang(s.language ?? "en");
    }).catch(() => {});
  }
  useEffect(refresh, []);
  return (
    <Section title="Voice input"
      desc="Speech to text for the chat box. Local runs on this PC; Groq runs in the cloud and costs the GPU nothing.">
      <div className="max-w-xs">
        <label className="label">Engine</label>
        <select className="input" value={engine}
          onChange={(e) => {
            const v = e.target.value;
            setEngine(v);
            api.updateSettings({ voice_engine: v }).then(() => {
              note(v === "groq"
                ? "Groq — dictation no longer touches your GPU."
                : "Local — private and offline, uses ~3 GB of VRAM while it listens.");
              refresh();
            }).catch(() => {});
          }}>
          <option value="local">Local — faster-whisper large-v3 (private, offline)</option>
            <option value="groq">Groq — whisper-large-v3 (free tier, no GPU cost)</option>
        </select>
      </div>
      {/* Whisper guesses the language from the accent when it is not told: English spoken with a
          Greek accent came back written in Greek. Pinning it is what "as spoken" needs. */}
      <div className="max-w-xs mt-3">
        <label className="label">Language you speak</label>
        <select className="input" value={lang}
          onChange={(e) => {
            const v = e.target.value;
            setLang(v);
            api.updateSettings({ voice_language: v }).then(() => {
              note(v ? "Voice now listens for " + (v === "en" ? "English." : "Greek.")
                     : "Voice now guesses the language (an accent can make it guess wrong).");
              refresh();
            }).catch(() => {});
          }}>
          <option value="en">English</option>
          <option value="el">Greek</option>
          <option value="">Auto-detect (can mistake an accent for another language)</option>
        </select>
        <p className="text-[11px] text-muted mt-1.5">
          Used when the chat box voice chip says <b className="text-text">as spoken</b>.
          With <b className="text-text">→ English</b> the result is always English.
        </p>
      </div>
      {engine === "groq" && (
        <div className="mt-3 max-w-md">
          <label className="label">Groq API key {hasKey && <span className="text-ok">· saved</span>}</label>
          <div className="flex gap-1.5">
            <input className="input flex-1" type="password" placeholder={hasKey ? "•••••••• (stored)" : "gsk_…"}
              value={keyInput} onChange={(e) => setKeyInput(e.target.value)} />
            <button className="btn-primary !px-3 !py-1 text-xs" disabled={!keyInput.trim()}
              onClick={() => {
                api.setKey("voice:groq", keyInput.trim()).then(() => {
                  setKeyInput(""); note("Key saved."); refresh();
                }).catch(() => note("Could not save the key."));
              }}>Save</button>
          </div>
          <p className="text-[11px] text-muted mt-1.5">
            Free at <b className="text-text">console.groq.com</b> — no credit card. The free tier is
            8 hours of audio a day, which you will not reach. Stored in the OS keychain, never in a file.
          </p>
          {task === "translate" && (
            <p className="text-[11px] text-muted mt-1.5">
              Your task is <b className="text-text">translate</b> — you speak any language and get
              English. That needs <code>whisper-large-v3</code>; the faster <code>turbo</code> model
              cannot translate at all, so the Studio substitutes the right one automatically.
            </p>
          )}
          {!hasKey && <p className="text-[11px] text-danger mt-1.5">No key yet — dictation will fail until one is saved.</p>}
        </div>
      )}
      {saved && <p className="text-[11px] text-ok mt-1">{saved}</p>}
    </Section>
  );
}

function AppearanceSection() {
  const theme = useStore((s) => s.theme);
  const setTheme = useStore((s) => s.setTheme);
  const skin = useStore((s) => s.skin);
  const feedDetail = useStore((s) => s.feedDetail);
  const setFeedDetail = useStore((s) => s.setFeedDetail);
  const showStatusBar = useStore((s) => s.showStatusBar);
  const setShowStatusBar = useStore((s) => s.setShowStatusBar);
  const [notifyDone, setNotifyDone] = useState(true);
  const [notifySaved, setNotifySaved] = useState("");
  useEffect(() => {
    api.settings().then((st) => setNotifyDone(st?.notify_turn_end !== false)).catch(() => {});
  }, []);
  return (
    <Section title="Appearance" desc="Theme and chrome for the whole studio.">
      <LookSwitcher />
      <p className="text-[11px] text-muted mt-1.5 mb-3 leading-snug max-w-md">
        The CLI look draws your chat the way Claude Code draws it in a console window — the
        same conversation, the same project, the same keys. Switching is safe in the middle
        of a turn. This sets the <b className="text-text/80">whole studio</b>; a single workspace
        can switch itself on from the chat box's settings menu (the ⚙ next to the model). The
        switcher is also at the bottom of the list on the left.
      </p>
      {/* THE SAME STORE FIELD AS THE COMPOSER'S MENU. A write is untouched by all three: an
          edit's diff is the work, a command's output is a note about the work. */}
      <div className="max-w-md mb-4" data-setting={settingSlug("Command output")}>
        <label className="label flex items-center gap-1.5"><Terminal size={12} /> Command output</label>
        <div className="flex rounded-md border border-line overflow-hidden">
          {FEED_DETAILS.map((d) => (
            <button key={d.id} type="button" onClick={() => setFeedDetail(d.id)} title={d.hint}
              className={cls("flex-1 px-3 py-1.5 text-xs transition-colors",
                feedDetail === d.id ? "bg-brand-600 text-white" : "text-muted hover:bg-panel2")}>
              {d.label}
            </button>
          ))}
        </div>
        <p className="text-[11px] text-muted mt-1.5 leading-snug">
          {detailSummary(feedDetail)} A file write is the same in all three — an edit's diff is the
          work, and only the note about the work is folded.
        </p>
      </div>
      <div className="max-w-xs">
        <label className="label flex items-center gap-1.5"><Palette size={12} /> Theme</label>
        <select className="input" value={theme} onChange={(e) => setTheme(e.target.value as any)}>
          {THEMES.map((t) => (<option key={t.id} value={t.id}>{t.label}</option>))}
        </select>
        {/* Say so rather than let the picker look broken: the console look brings its own palette. */}
        {skin === "cli" && (
          <p className="text-[11px] text-muted mt-1 leading-snug">
            The CLI look uses the console palette, so this is on hold. It applies again when you
            go back to the Studio look.
          </p>
        )}
      </div>
      <label className="flex items-center gap-2 cursor-pointer select-none mt-3">
        <input type="checkbox" checked={showStatusBar} onChange={(e) => setShowStatusBar(e.target.checked)} />
        <span className="text-sm">Show the bottom status bar (CPU / RAM / disk)</span>
      </label>
      {showStatusBar && (
        <div className="mt-2 ml-6 max-w-xs rounded border border-line bg-panel/60 p-2">
          <BarEditorBody />
          <p className="text-[11px] text-muted/70 mt-2 px-1">
            The same controls sit behind the ⚙ on the bar itself.
          </p>
        </div>
      )}
      <label className="flex items-start gap-2 cursor-pointer select-none mt-3">
        <input type="checkbox" className="mt-0.5" checked={notifyDone}
          onChange={(e) => {
            const v = e.target.checked;
            setNotifyDone(v);
            api.updateSettings({ notify_turn_end: v }).then(() => {
              setNotifySaved(v ? "On — you'll be told when a workspace finishes."
                               : "Off — no desktop notifications.");
              window.setTimeout(() => setNotifySaved(""), 2600);
            }).catch(() => {});
          }} />
        <span>
          <span className="text-sm">Tell me when a turn finishes</span>
          <span className="block text-[11px] text-muted">
            A desktop notification and a taskbar flash when any workspace finishes — not just the
            one on screen. Stays quiet while you're watching that workspace. Takes effect within
            about fifteen seconds; no restart needed.
          </span>
        </span>
      </label>
      {notifySaved && <p className="text-[11px] text-ok mt-1">{notifySaved}</p>}
    </Section>
  );
}

// Three switches for the Workspace and the bottom bar. Each is on unless somebody turned it off.
const STUDIO_SWITCHES: { key: string; label: string; why: string }[] = [
  { key: "needs_you", label: "Who needs you",
    why: "A reading in the bottom bar: how many projects stopped to ask you a question, and how many are still working. It draws nothing while they are all quiet. Choose whether the bar carries it with the gear at the right-hand end of the bar; switched off here, it is not polled either." },
  { key: "diff_notes", label: "Comment on a diff",
    why: "Write a remark on a line of a diff, in the chat or in a checkpoint, collect several, and hand them to the agent in one message with the code quoted." },
  { key: "perf_fast", label: "Instant window",
    why: "The backend answers from memory while the files behind an answer have not changed. Off: every request reads from disk, which is slower." },
];

function SwitchesSection() {
  const [off, setOff] = useState<Record<string, boolean>>({});
  useEffect(() => {
    api.settings().then((st) =>
      setOff(Object.fromEntries(STUDIO_SWITCHES.map((r) => [r.key, st?.[r.key] === false])))).catch(() => {});
  }, []);
  function flip(key: string, on: boolean) {
    setOff((o) => ({ ...o, [key]: !on }));
    api.updateSettings({ [key]: on }).catch((e) => toast("Could not save: " + String(e?.message || e), "danger"));
  }
  return (
    <Section title="Workspace switches" desc="What the Workspace and the bottom bar do for you.">
      <div className="space-y-3">
        {STUDIO_SWITCHES.map((r) => (
          <label key={r.key} data-setting={settingSlug(r.label)} className="flex items-start gap-2 cursor-pointer select-none">
            <input type="checkbox" className="mt-0.5" checked={!off[r.key]} onChange={(e) => flip(r.key, e.target.checked)} />
            <span>
              <span className="text-sm">{r.label}</span>
              <span className="block text-xs text-muted mt-0.5 max-w-xl">{r.why}</span>
            </span>
          </label>
        ))}
      </div>
    </Section>
  );
}

// Planning — how a job gets broken up before it is built.
//
// Neither switch is a house rule. Plan mode costs a turn and is the wrong answer to a one-line
// edit, so it is off until you ask for it. The phase tools are worth switching off if you never
// open the panel. Both live here rather than in the composer because you set them once.
// ---------------------------------------------------------------- what agents are told
//
// Every capability the Studio gives an agent arrives as a paragraph in its system prompt, and a
// paragraph is paid for on every turn whether the turn uses it or not. This is the one place that
// lists all of them, each with its own switch and the tokens it costs, so the prompt is a budget
// the person sets rather than a pile that grows with every feature.

interface NoteRow { key: string; label: string; why: string; default: boolean; tokens: number; on?: boolean }

const NOTE_CATALOG: NoteRow[] = [
  { key: "cc_delegate", label: "Tasks for other agents", default: true, tokens: 289,
    why: "How a chat gives a task to GPT, or to another Claude account, and gets the answer back." },
  { key: "cc_agent_bridge", label: "Claude and GPT agents", default: true, tokens: 133,
    why: "Tells Claude how to call Codex, and Codex how to call Claude. Sent only while Tasks for other agents is off." },
  { key: "cc_web_tools", label: "Blocked web pages and search", default: true, tokens: 138,
    why: "A stealth fetch for pages that refuse robots, and a keyless search." },
  { key: "cc_graphify", label: "Code graph", default: true, tokens: 544,
    why: "Where a symbol is and what calls it, from the live graph instead of grep." },
  { key: "cc_phases", label: "Build phases panel", default: true, tokens: 213,
    why: "Show Build phases in the left sidebar and let the agent update the phase list." },
  { key: "cc_1m", label: "1M context", default: true, tokens: 97,
    why: "Allows 1M context. Off limits new Claude sessions to 200k, including native 1M models." },
  { key: "cc_fable_efficient", label: "Token economy", default: true, tokens: 279,
    why: "Act on what is known, do not re-derive, lead with the outcome, and batch shell commands so one round trip does the work of several. Claude models." },
  { key: "cc_force_plan", label: "Force plan mode", default: false, tokens: 174,
    why: "Starts every conversation in plan mode. The plan note is sent while a session is in plan mode." },
  { key: "cc_memory", label: "Memory", default: true, tokens: 0,
    why: "Claude Code's own memory. Off switches it off in Claude Code itself. No note is sent either way." },
];

function AgentNotesSection({ sync, refresh }: { sync: Record<string, (v: boolean) => void>; refresh: string }) {
  const [rows, setRows] = useState<NoteRow[]>(NOTE_CATALOG);
  const [measured, setMeasured] = useState(false);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState("");
  useEffect(() => {
    let dead = false;
    api.settings().then((st) => {
      if (dead) return;
      setRows((rs) => rs.map((r) => ({ ...r, on: st?.[r.key] === undefined ? r.default : !!st[r.key] })));
    }).catch(() => {});
    // The backend measures the real sizes; an older backend has no such route and the list above stands.
    api.agentNotes().then((d) => {
      if (dead || !d?.notes?.length) return;
      setRows((rs) => rs.map((r) => { const m = d.notes.find((n) => n.key === r.key); return m ? { ...r, tokens: m.tokens, on: m.on } : r; }));
      setMeasured(true);
    }).catch(() => {});
    return () => { dead = true; };
  }, [refresh]);
  const flip = (r: NoteRow, v: boolean) => {
    setBusy(r.key);
    setRows((rs) => rs.map((x) => (x.key === r.key ? { ...x, on: v } : x)));
    api.updateSettings({ [r.key]: v })
      .then(() => { setNote((v ? "On: " : "Off: ") + r.label + ". Takes effect on the next message."); sync[r.key]?.(v); })
      .catch((e) => setNote("could not save: " + String(e?.message || e)))
      .finally(() => setBusy(""));
  };
  // The bridge note stands in for the note on tasks: an agent gets one of the two, not both.
  const tasks = rows.some((r) => r.key === "cc_delegate" && r.on);
  const total = rows.reduce((s, r) => s + (r.on && !(tasks && r.key === "cc_agent_bridge") ? r.tokens : 0), 0) + 207;
  return (
    <div className="mt-6 pt-4 border-t border-line">
      <div className="flex items-baseline justify-between gap-3">
        <div>
          <div className="text-sm">What every agent is told</div>
          <div className="text-xs text-muted mt-0.5 max-w-xl">
            Each capability is one paragraph in the agent's system prompt, paid on every turn. Switch
            off what a project does not need; the agent simply will not know that tool exists.
            {measured ? " Sizes are measured from the notes as they are today." : " Sizes are the last measured values."}
          </div>
        </div>
        <div className="text-right shrink-0">
          <div className="text-xs text-muted">per turn, about</div>
          <div className="text-sm tabular-nums">{total.toLocaleString()} tokens</div>
        </div>
      </div>
      <div className="space-y-1.5 mt-3">
        {rows.map((r) => (
          <label key={r.key} data-setting={settingSlug(r.label)} className="flex items-start gap-2 cursor-pointer select-none">
            <input type="checkbox" className="mt-0.5" checked={!!r.on} disabled={busy === r.key}
              onChange={(e) => flip(r, e.target.checked)} />
            <span className="flex-1 min-w-0">
              <span className="text-xs">
                {r.label}
                <span className="text-muted/70 tabular-nums"> · ~{r.tokens} tokens</span>
              </span>
              <span className="block text-[11px] text-muted max-w-xl">{r.why}</span>
            </span>
          </label>
        ))}
      </div>
      <div className="mt-3 flex items-start gap-2 select-none opacity-70">
        <input type="checkbox" className="mt-0.5" checked disabled />
        <span className="flex-1 min-w-0">
          <span className="text-xs">Browser rule<span className="text-muted/70 tabular-nums"> · ~207 tokens · always</span></span>
          <span className="block text-[11px] text-muted max-w-xl">Never kill every browser on the machine. A safety rule, so it has no switch.</span>
        </span>
      </div>
      {!!note && <div className="text-xs text-ok mt-2">{note}</div>}
    </div>
  );
}

function PlanningPane() {
  const [phases, setPhases] = useState(true);
  const [forcePlan, setForcePlan] = useState(false);
  const [phaseArchive, setPhaseArchive] = useState(true);
  const [agentProfiles, setAgentProfiles] = useState(true);
  const [delegate, setDelegate] = useState(true);
  const [saved, setSaved] = useState("");
  useEffect(() => {
    api.settings().then((st) => {
      setPhases(st?.cc_phases !== false);
      setForcePlan(!!st?.cc_force_plan);
      setPhaseArchive(st?.cc_phase_archive !== false);
      setAgentProfiles(st?.cc_agent_profiles !== false);   // on unless explicitly off
      setDelegate(st?.cc_delegate !== false);
    }).catch(() => {});
  }, []);
  function save(patch: any, note: string) {
    api.updateSettings(patch).then(() => {
      setSaved(note);
      window.setTimeout(() => setSaved(""), 2600);
    }).catch(() => {});
  }
  return (
    <Section title="Planning & review"
      desc="Whether Claude plans before it builds and writes the phases down, and what every agent is told.">
      <label className="flex items-start gap-2 cursor-pointer select-none">
        <input type="checkbox" className="mt-0.5" checked={forcePlan}
          onChange={(e) => { setForcePlan(e.target.checked); save({ cc_force_plan: e.target.checked },
            e.target.checked ? "Plan mode forced — every chat now researches and proposes first."
                             : "Plan mode released — the composer's mode is back in charge."); }} />
        <span>
          <span className="text-sm">Force plan mode</span>
          <span className="block text-xs text-muted mt-0.5 max-w-xl">
            Every message starts Claude in plan mode, on any model, whatever the composer's
            permission-mode selector says. Claude researches and proposes, and changes no file
            until you approve. Off = the composer decides, message by message.
          </span>
        </span>
      </label>

      <label className="flex items-start gap-2 cursor-pointer select-none mt-4">
        <input type="checkbox" className="mt-0.5" checked={phases}
          onChange={(e) => { setPhases(e.target.checked); save({ cc_phases: e.target.checked },
            e.target.checked ? "Build phases on — the Phases panel fills on any model."
                             : "Build phases off — only a model that ships the phase tools will fill the panel."); }} />
        <span>
          <span className="text-sm">Build phases</span>
          <span className="block text-xs text-muted mt-0.5 max-w-xl">
            Claude Code ships its phase tools to Haiku only — Opus and Sonnet sessions get none, so
            the Phases panel stays empty on them. This hands the tools to every model and asks the
            session to keep the list current. Off = no phase tools and no note; the panel then only
            shows phases a model happened to write by itself.
          </span>
        </span>
      </label>

      {phases && (
        <label className="flex items-start gap-2 cursor-pointer select-none ml-6 mt-2">
          <input type="checkbox" className="mt-0.5" checked={phaseArchive}
            onChange={(e) => { setPhaseArchive(e.target.checked); save({ cc_phase_archive: e.target.checked },
              e.target.checked ? "A finished phase list now leaves the session's task list after half an hour."
                               : "The session's task list keeps every finished phase again."); }} />
          <span>
            <span className="text-sm">…and keep the phase list short</span>
            <span className="block text-xs text-muted mt-0.5 max-w-xl">
              Claude Code repeats the <b className="text-text/80">whole</b> task list in a reminder
              every few tool calls, and in a long session that list only grows: one session here had
              554 finished phases, about 10,000 tokens each time. This moves a finished list out of it
              half an hour after its last change. The Phases panel still shows it with the earlier
              sets, and nothing is deleted. On by default.
            </span>
          </span>
        </label>
      )}

      <label className="flex items-start gap-2 cursor-pointer select-none mt-4">
        <input type="checkbox" className="mt-0.5" checked={delegate}
          onChange={(e) => { setDelegate(e.target.checked); save({ cc_delegate: e.target.checked },
            e.target.checked ? "Tasks for other agents on. New conversations can use it."
                             : "Tasks for other agents off."); }} />
        <span>
          <span className="text-sm">Tasks for other agents: GPT and Claude</span>
          <span className="block text-xs text-muted mt-0.5 max-w-xl">
            Tell the chat "give this to GPT" or "send this to account 2". The chat's agent starts that agent
            in the same folder, you see its card and its steps, and the answer comes back to the chat. It can
            edit files only if the chat can edit without a question.
          </span>
        </span>
      </label>

      <label className="flex items-start gap-2 cursor-pointer select-none mt-4">
        <input type="checkbox" className="mt-0.5" checked={agentProfiles}
          onChange={(e) => { setAgentProfiles(e.target.checked); save({ cc_agent_profiles: e.target.checked },
            e.target.checked ? "Agent profiles on — ask for an agent on a model and effort, and that is what runs."
                             : "Agent profiles off — subagents take the model and effort of the conversation."); }} />
        <span>
          <span className="text-sm">Agent profiles: exact model and effort for each agent</span>
          <span className="block text-xs text-muted mt-0.5 max-w-xl">
            Claude Code's Agent tool can pick a model family for a subagent, but never an exact version
            and never an effort. This gives every chat one agent type per model and effort, from the
            installed Claude Code's own model list: <b className="text-text/80">opus-5-6-xhigh</b>,
            sonnet-5-6-high, fable-5-1-max, haiku-4-5 and the rest. Ask for "an Opus 5.6 agent at
            xhigh" and that is what runs, with no question first. Each agent's card shows the model and
            effort it really ran at, read from its own transcript. Costs about 770 tokens a session
            (measured: the agent list and one short rule), read from the cache after the first
            message. On by default.
          </span>
        </span>
      </label>

      {!!saved && <div className="text-xs text-ok mt-3">{saved} Takes effect on your next message.</div>}

      <AgentNotesSection refresh={saved}
        sync={{ cc_phases: setPhases, cc_force_plan: setForcePlan, cc_delegate: setDelegate }} />
    </Section>
  );
}

// A left rail instead of one long scroll: the settings page had nine stacked cards and
// finding anything meant scrolling past all of them.
// ---------------------------------------------------------------- skills
//
// A skill is a folder under ~/.claude/skills with a SKILL.md in it: instructions Claude loads
// only when it needs them. Two things about the cost, because they are different and both
// matter:
//
//   * The DESCRIPTION of every installed skill is in context on every turn, whether the skill is
//     used or not. It is the only thing the model reads when deciding to load one, so it is the
//     price of the skill EXISTING.
//   * The BODY costs nothing until the switch below is on. That is what the switch does: it
//     writes `disable-model-invocation` into the file, so a skill that is off cannot be loaded.
//
// A new skill therefore arrives OFF. Nothing installs itself into your prompt.

function SkillsSection() {
  const lib = useSkills();
  const on = lib.skills.filter((s) => s.enabled).length;

  return (
    <Section title="Skills"
      desc="Active skills are available to workspace agents. Each agent can read the instructions when relevant."
      right={<div className="text-xs text-muted text-right">
        <div><span className="text-text tabular-nums">{on}</span> of {lib.skills.length} on</div>
        <button className="text-brand hover:underline inline-flex items-center gap-1"
          onClick={() => lib.load()}><RefreshCw size={11} /> refresh</button>
      </div>}>
      <SkillsBrowser lib={lib} layout="rail"
        empty="No skills installed. They live in ~/.claude/skills/<name>/SKILL.md, and the Studio installs the bundled ones there when it starts." />
      <SkillsTransfer lib={lib} />
      <p className="text-[11px] text-muted/70 mt-3 leading-relaxed">
        A new skill arrives <span className="text-muted">off</span> — nothing adds itself to your prompt —
        unless it is marked <span className="text-muted">required</span>, because a rule depends on it.
        A change applies to your next message, in every project. The same list is beside your code
        in the Workspace, behind the wand.
      </p>
    </Section>
  );
}

// ---------------------------------------------------------------- find a setting
//
// Several panes, and no way to guess which one holds a switch. This is the map: what a setting is
// called, what it does, and which pane holds it.
//
// It is a MAP, NOT A SECOND COPY. The control stays the one place it always was; this only says
// where to go. `also` is the words somebody would actually type, which are rarely the words on the
// label. settingsswitches.test.ts demands this list cover every switch and every agent note.
interface Find { label: string; pane: string; what: string; also?: string }

const FIND: Find[] = [
  // General
  { label: "Who needs you", pane: "general",
    also: "attention blocked waiting idle working bottom bar status needs_you question across projects inbox pill",
    what: "A reading in the bottom bar: how many projects stopped to ask you a question, and how many are working." },
  { label: "Comment on a diff", pane: "general",
    also: "review annotate diff_notes line comment feedback checkpoint changes remark",
    what: "Write a remark on a line of a diff and hand the batch to the agent with the code quoted." },
  { label: "Instant window", pane: "general",
    also: "speed fast slow lag responsive cache caching latency workspace switch instant performance perf_fast stale",
    what: "The backend answers from memory while the files behind an answer have not changed." },
  { label: "Command output", pane: "general", also: "chat feed minimal normal full shell bash lines truncate show more verbose quiet",
    what: "How much of what a command printed the chat shows: minimal, normal or full." },

  // Skills
  { label: "Skills", pane: "skills", also: "skill claude enable disable wand",
    what: "Manage the skills available to workspace agents." },

  // Planning & review — the agent notes
  { label: "Claude and GPT agents", pane: "planning", also: "bridge delegate codex call each other cc_agent_bridge",
    what: "Tells Claude how to call Codex, and Codex how to call Claude." },
  { label: "Blocked web pages and search", pane: "planning", also: "403 cloudflare stealth fetch scrapling", what: "A stealth fetch for pages that refuse robots, and a keyless search." },
  { label: "Code graph", pane: "planning", also: "graphify symbol callers grep", what: "Where a symbol is and what calls it, from the live graph instead of grep." },
  { label: "Build phases panel", pane: "planning", also: "tasks steps progress", what: "Show Build phases in the left sidebar and let the agent update the phase list." },
  { label: "Keep the phase list short", pane: "planning", also: "tasks reminder archive tokens bloat finished phases", what: "Move a finished phase list out of the session's task list, which Claude Code repeats every few tool calls." },
  { label: "1M context", pane: "planning", also: "context window 200k long", what: "Whether new Claude sessions may use the 1M window." },
  { label: "Token economy", pane: "planning", also: "cheap model routing shell batching round trip", what: "How a Claude session is told to spend." },
  { label: "Force plan mode", pane: "planning", also: "planning first ask", what: "Every turn starts in plan mode." },
  { label: "Memory", pane: "planning", also: "remember recall facts", what: "The file-backed memory an agent writes to." },

  // The other panes, at pane level
  { label: "Appearance", pane: "general", also: "theme dark light skin look colour status bar notification", what: "Theme and the look of the Studio." },
  { label: "Phone access", pane: "phone", also: "mobile app iphone android pair code qr connect remote wifi tailscale device phone_access",
    what: "Read and answer your chats from your phone. Make a code here and enter it on the phone." },
  { label: "Keep the PC awake", pane: "phone", also: "sleep standby power phone_awake",
    what: "The PC does not sleep while an agent works, so the phone can reach it." },
  { label: "Use it anywhere", pane: "phone", also: "phone outside away remote internet cloudflare tunnel tailscale funnel domain microphone https phone_away",
    what: "A fixed address, so the phone works on any network and its microphone works too." },
  { label: "Voice", pane: "general", also: "speech dictation groq whisper microphone", what: "Which engine turns your speech into text." },
  { label: "Claude Code", pane: "models", also: "sign in login install update version anthropic", what: "Claude's install and sign-in on this PC." },
  { label: "Codex", pane: "models", also: "openai gpt sign in login install update", what: "Codex's install and sign-in on this PC." },
  { label: "API keys", pane: "models", also: "token secret openai anthropic key", what: "Keys for Anthropic and OpenAI." },
  { label: "Plugins", pane: "plugins", also: "tabs background helpers on off", what: "Every optional tab and background helper, on or off." },
  { label: "Cost", pane: "cost", also: "spend money usage dollars budget cap limit tokens", what: "What the agents have cost, and on what." },
  { label: "Prompt cache", pane: "cost", also: "cache guard compact screenshots expire", what: "Keeps a long session's cache from being written again." },
  { label: "Tasks for other agents", pane: "planning", also: "delegate gpt codex claude account subagent hand over ask cc_delegate", what: "A chat gives a task to GPT, or to another Claude account, and gets the answer back." },
  { label: "Agent profiles", pane: "planning", also: "subagent model effort opus sonnet fable haiku cc_agent_profiles", what: "One agent type per exact model and effort, for every chat." },
  { label: "Claude accounts", pane: "agents", also: "switch second account sign in login add", what: "The Claude accounts saved on this PC, and which one is in use." },
  { label: "Coding agents", pane: "agents", also: "codex claude account switch terminal cli", what: "An agent's own terminal interface, in a box of its own." },
];

/**
 * Go to a setting: open its pane, then light the row up.
 *
 * The pane renders on the next frame, so the row is not there when the click is handled. Rather
 * than guess one delay, it tries a few times and gives up quietly — a search that scrolls
 * nowhere is better than one that throws.
 */
function landOn(label: string) {
  const id = settingSlug(label);
  let tries = 0;
  const go = () => {
    const el = document.querySelector('[data-setting="' + id + '"]') as HTMLElement | null;
    if (!el) {
      if (++tries < 8) window.setTimeout(go, 60);
      return;
    }
    el.scrollIntoView({ block: "center", behavior: "smooth" });
    el.classList.add("ring-2", "ring-brand", "rounded-lg");
    window.setTimeout(() => el.classList.remove("ring-2", "ring-brand", "rounded-lg"), 2200);
  };
  window.setTimeout(go, 40);
}

const PANES: { id: string; label: string; icon: React.ReactNode; render: () => React.ReactNode }[] = [
  {
    id: "general", label: "General", icon: <SlidersHorizontal size={14} />,
    render: () => (<><AppearanceSection /><SwitchesSection /><VoiceEngineSection /></>),
  },
  {
    id: "phone", label: "Phone", icon: <Smartphone size={14} />,
    render: () => <PhonePane />,
  },
  {
    id: "models", label: "Models", icon: <Boxes size={14} />,
    render: () => (<><ClaudeAccountSection /><CodexAccountCard /><ApiKeysSection /></>),
  },
  {
    id: "plugins", label: "Plugins", icon: <Puzzle size={14} />,
    render: () => <PluginsSection />,
  },
  // Beside Plugins, because they are the same kind of thing to a person: something extra that
  // Claude can use, that you switch on and off.
  {
    id: "skills", label: "Skills", icon: <Wand2 size={14} />,
    render: () => <SkillsSection />,
  },
  {
    id: "cost", label: "Cost", icon: <DollarSign size={14} />,
    render: () => <><CostSection /><CacheGuardSection /></>,
  },
  {
    id: "planning", label: "Planning & review", icon: <ListChecks size={14} />,
    render: () => <PlanningPane />,
  },
  // Last on purpose: the bottom of the left rail. Everything above configures the Studio;
  // this one launches an agent in its own interface, in a box of its own.
  {
    id: "agents", label: "Coding agents", icon: <SquareTerminal size={14} />,
    render: () => <><ClaudeAccountsCard /><CodexAccountCard /><AgentTerminal /></>,
  },
];

export default function Settings() {
  const [pane, setPane] = useState(() => {
    // `/settings?pane=cost` opens one pane directly: a link in a reply or a feature check can
    // point at the switch it talks about. Otherwise the last pane this browser had open.
    try {
      const asked = new URLSearchParams(location.search).get("pane") || "";
      if (asked && PANES.some((p) => p.id === asked)) return asked;
    } catch { /* ignore */ }
    try { return localStorage.getItem("settings-pane") || "general"; } catch { return "general"; }
  });
  const [q, setQ] = useState("");
  const cur = PANES.find((p) => p.id === pane) || PANES[0];
  const pick = (id: string) => {
    setPane(id);
    try { localStorage.setItem("settings-pane", id); } catch { /* ignore */ }
  };
  const paneLabel = (id: string) => PANES.find((p) => p.id === id)?.label || id;

  // Match the label, what it does, AND the words somebody would actually type. Every word has to
  // hit something, so "cache idle" narrows rather than widening.
  const hits = useMemo(() => {
    const words = q.trim().toLowerCase().split(/\s+/).filter(Boolean);
    if (!words.length) return [];
    return FIND.filter((f) => {
      const hay = (f.label + " " + f.what + " " + (f.also || "") + " " + paneLabel(f.pane)).toLowerCase();
      return words.every((w) => hay.includes(w));
    }).slice(0, 20);
  }, [q]);

  const goTo = (f: Find) => { pick(f.pane); setQ(""); landOn(f.label); };

  return (
    <div className="max-w-6xl mx-auto pb-12">
      <div className="mb-4 flex items-center gap-4 flex-wrap">
        <h2 className="text-lg font-semibold flex items-center gap-2">
          <SettingsIcon size={18} className="text-brand" /> Settings
        </h2>
        {/* THE WAY IN. Several panes and no way to guess which one holds a setting; this is that way. */}
        <div className="relative flex-1 min-w-[16rem] max-w-md">
          <input className="input w-full text-sm" value={q} autoComplete="off"
            placeholder="Find a setting — try theme, tokens, cache, diff"
            onChange={(e) => setQ(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Escape") setQ(""); if (e.key === "Enter" && hits[0]) goTo(hits[0]); }} />
          {!!q.trim() && (
            <div className="absolute z-30 mt-1 w-full max-h-[26rem] overflow-auto rounded-xl border border-line bg-panel shadow-xl">
              {hits.length === 0 ? (
                <div className="px-3 py-3 text-xs text-muted">Nothing matches that.</div>
              ) : hits.map((f) => (
                <button key={f.pane + "/" + f.label} type="button" onClick={() => goTo(f)}
                  className="w-full text-left px-3 py-2 hover:bg-panel2/70 border-b border-line/40 last:border-0">
                  <div className="flex items-center gap-2">
                    <span className="text-sm">{f.label}</span>
                    <span className="chip text-[9px] ml-auto shrink-0">{paneLabel(f.pane)}</span>
                  </div>
                  <div className="text-[11px] text-muted mt-0.5">{f.what}</div>
                </button>
              ))}
            </div>
          )}
        </div>
      </div>
      <div className="flex gap-5 items-start">
        <nav className="w-44 shrink-0 sticky top-4 space-y-0.5">
          {PANES.map((p) => (
            <button key={p.id} onClick={() => pick(p.id)}
              className={cls("w-full text-left px-3 py-2 rounded-lg text-sm flex items-center gap-2 transition-colors",
                p.id === cur.id ? "bg-panel2 text-text font-medium" : "text-muted hover:text-text hover:bg-panel2/50")}>
              <span className={p.id === cur.id ? "text-brand" : ""}>{p.icon}</span>
              {p.label}
            </button>
          ))}
          {/* Bottom of the rail, under everything that configures the studio: how the studio
              is DRAWN. It sits here rather than inside a pane because it is one click and it
              changes the whole window — you want it reachable from any pane. */}
          <LookSwitcher rail />
        </nav>
        <div className="flex-1 min-w-0 space-y-5">{cur.render()}</div>
      </div>
    </div>
  );
}
