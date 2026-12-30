import { useEffect, useState } from "react";
import { Check, Loader2, Plus, Trash2 } from "lucide-react";
import { api } from "../api/client";
import type { ClaudeAccount, ClaudeAccounts } from "../types";
import { AgentMark } from "./ExplorerAgents";
import { cls, pollWhileVisible } from "./ui";
import { fmtDur, rowsOf } from "./usageRows";

/** Fired on window when another Claude account comes into use, so the plan bar reads again. */
export const ACCOUNT_EVENT = "studio-claude-account";
const say = (e: unknown) => (e instanceof Error ? e.message : String(e));

/** The Claude accounts saved on this PC; a click on one uses it.
 *
 *  One list in three places: the usage card, the agent menu of the chat box (`compact`), and
 *  Settings -> Coding agents (`manage`, which can also remove one). It asks while it is on screen
 *  only, and quickly only while a browser sign-in is open. */
export function ClaudeAccountList({ compact = false, manage = false }: { compact?: boolean; manage?: boolean }) {
  const [list, setList] = useState<ClaudeAccounts>();
  const [busy, setBusy] = useState("");
  const [note, setNote] = useState<{ text: string; bad: boolean }>();
  const [adding, setAdding] = useState(false);

  useEffect(() => {
    let live = true;
    const stop = pollWhileVisible(async () => {
      try {
        const r = await api.claudeAccounts();
        if (!live) return;
        setList(r);
        if (r.login?.pending) setAdding(true);
        else if (adding) {
          setAdding(false);
          if (r.login?.success) {
            setNote({ bad: false, text: r.login.agent
              ? `Account ${r.login.agent} is ready for agents. In a chat, say: send this to account ${r.login.agent}.`
              : r.login.same
              ? `You signed in to ${r.login.email} again, the account in use. To add a different one, change the account on the browser page first.`
              : `${r.login.email} is added.` });
            window.dispatchEvent(new Event(ACCOUNT_EVENT));
          } else if (r.login?.error) setNote({ bad: true, text: r.login.error });
        }
      } catch (e) {
        if (live) setList((old) => old?.accounts ? old : { ok: false, error: "Accounts unavailable. Restart the Studio backend after the update." });
      }
    }, adding ? 2000 : 15000);
    return () => { live = false; stop(); };
  }, [adding]);

  async function run(name: string, fn: () => Promise<void>) {
    setBusy(name); setNote(undefined);
    try { await fn(); } catch (e) { setNote({ bad: true, text: say(e) }); }
    setBusy("");
  }
  const use = (a: ClaudeAccount) => run(a.id, async () => {
    const r = await api.claudeAccountSwitch(a.id);
    if (!r.ok) throw Error(r.error || "The switch failed.");
    setList(r);
    setNote({ bad: false, text: `${a.name} is in use.` });
    window.dispatchEvent(new Event(ACCOUNT_EVENT));
  });
  const forget = (a: ClaudeAccount) => run("forget" + a.id, async () => {
    const r = await api.claudeAccountForget(a.id);
    if (!r.ok) throw Error(r.error || "The account was not removed.");
    setList(r);
  });
  const add = () => run("add", async () => {
    const r = await api.claudeAccountAdd();
    if (!r.ok) throw Error(r.error || "The sign-in did not start.");
    setAdding(true);
  });
  const signAgent = (a: ClaudeAccount) => run("agent" + a.id, async () => {
    const r = await api.claudeAccountAgent(a.id);
    if (!r.ok) throw Error(r.error || "The sign-in did not start.");
    setAdding(true);
  });
  const cancel = () => run("add", async () => { await api.claudeAccountAddCancel(); setAdding(false); });

  const accounts = list?.accounts || [];
  const working = Array.isArray(list?.busy) ? list.busy : [];
  return (
    <div className="space-y-1 text-xs" data-claude-accounts>
      {!compact && <div className="text-muted text-[11px] font-medium px-1">Claude accounts</div>}
      {accounts.map((a) => {
        const meters = rowsOf(a.usage);
        const off = a.active || a.expired || !!busy || working.length > 0;
        return (
          <div key={a.id} className={cls("flex items-center rounded-md", a.active ? "bg-panel2/60" : "hover:bg-panel2")}>
            <button type="button" disabled={off} onClick={() => use(a)} aria-pressed={a.active}
              title={a.active ? "In use" : a.expired ? "The saved login has expired. Add the account again." : `Use ${a.name}`}
              className={cls("flex items-center gap-2 flex-1 min-w-0 text-left", compact ? "px-1.5 py-1" : "p-2", off && !a.active && "cursor-default")}>
              <span className="w-3 shrink-0">
                {busy === a.id ? <Loader2 size={12} className="animate-spin" /> : a.active && <Check size={13} className="text-ok" />}
              </span>
              <span className="flex-1 min-w-0">
                <span className={cls("block truncate", a.active ? "font-medium text-text" : "text-text/85")}>{accounts.length > 1 && <span className="text-muted">{a.number} · </span>}{a.name}</span>
                {!compact && <span className="block text-muted truncate">{[a.plan, a.workspace].filter(Boolean).join(" · ")}</span>}
              </span>
              <span className="shrink-0 text-[10px] text-muted text-right tabular-nums">
                {a.expired ? <span className="text-warn">Sign in again</span>
                  : compact ? (meters.length ? meters.slice(0, 2).map((m) => `${Math.round(m.percent)}% ${m.short}`).join(" · ") : a.active ? "in use" : "use")
                  : meters.length ? meters.slice(0, 3).map((m) => (
                    <span key={m.key} className="flex gap-2 items-center justify-end"
                      title={m.reset_seconds > 0 ? `${m.label} resets in ${fmtDur(m.reset_seconds)}` : m.label}>
                      <span className="w-12 bg-line h-1 rounded-full overflow-hidden">
                        <span className="block h-full bg-brand" style={{ width: Math.min(100, m.percent) + "%" }} /></span>
                      {Math.round(m.percent)}% {m.short}</span>))
                  : a.active ? "" : "Use"}
                {!compact && !a.active && !!a.usage?.at && meters.length > 0 &&
                  <span className="block opacity-70">read {new Date(a.usage.at * 1000).toLocaleString([], { weekday: "short", hour: "2-digit", minute: "2-digit" })}</span>}
              </span>
            </button>
            {manage && (
              <button type="button" disabled={!!busy || adding} onClick={() => signAgent(a)}
                title={a.agent ? `A chat can send a task to account ${a.number}. Click to sign in again.`
                  : `Sign in once more, so that a chat can send a task to account ${a.number}`}
                className={cls("px-2 py-1 shrink-0 text-[11px] hover:underline disabled:opacity-50", a.agent ? "text-ok" : "text-brand")}>
                {a.agent ? "Agents ready" : "Sign in for agents"}</button>
            )}
            {manage && !a.active && (
              <button type="button" className="p-2 text-muted hover:text-danger disabled:opacity-50" disabled={!!busy}
                title={`Remove ${a.name} from this PC`} aria-label={`Remove ${a.name} from this PC`}
                onClick={() => { if (window.confirm(`Remove the saved login of ${a.name} from this PC?`)) void forget(a); }}><Trash2 size={13} /></button>
            )}
          </div>
        );
      })}
      {!list && <div className="px-1 text-muted">…</div>}
      {adding ? (
        <div className="px-1 py-1 text-muted leading-snug">
          <span className="inline-flex items-center gap-1.5"><Loader2 size={12} className="animate-spin" /> Complete the sign-in in your browser.</span>
          <button type="button" className="ml-2 text-brand hover:underline disabled:opacity-50" disabled={!!busy} onClick={cancel}>Cancel</button>
          <div className="text-[11px]">The page uses the account that is signed in there. {list?.login?.agent
            ? `It must be ${accounts.find((a) => a.number === list.login?.agent)?.name || `account ${list.login.agent}`}.`
            : "Change it on that page to add a different one."}</div>
        </div>
      ) : list?.accounts && (
        <button type="button" disabled={!!busy} onClick={add}
          className={cls("flex gap-1.5 items-center text-left hover:text-brand disabled:opacity-50", compact ? "px-1.5 py-1 text-muted" : "px-1 py-1")}>
          <Plus size={13} /> Add Claude account</button>
      )}
      {note && <p className={cls("px-1 break-words leading-snug", note.bad ? "text-warn" : "text-ok")} role="status">{note.text}</p>}
      {list?.error && <p className="px-1 text-warn">{list.error}</p>}
      {accounts.length > 1 && (working.length > 0
        ? <p className="px-1 text-[11px] text-muted leading-snug">Claude works in {working.slice(0, 3).join(", ")}{working.length > 3 ? ` and ${working.length - 3} more` : ""}. Switch when it is done. Background work counts for 15 minutes.</p>
        : (list?.warm?.tokens || 0) >= 100_000
        ? <p className="px-1 text-[11px] text-warn leading-snug">A switch sends {list!.warm!.chats === 1 ? "1 recent chat" : `${list!.warm!.chats} recent chats`} in full again on the next message (about {Math.round(list!.warm!.tokens / 1000)}k tokens). One hour after their last turn, a switch adds no cost.</p>
        : !compact && <p className="px-1 text-[11px] text-muted leading-snug">A switch applies to all workspaces and to the claude command on this PC. Your chats stay.</p>)}
    </div>
  );
}

/** Settings -> Coding agents. */
export function ClaudeAccountsCard() {
  return (
    <div className="card p-3 mb-3 space-y-2 text-sm">
      <div className="flex items-center gap-2"><AgentMark id="claude" size={16} /><span className="font-semibold">Claude Code in the chat</span></div>
      <ClaudeAccountList manage />
      <p className="text-[11px] text-muted leading-snug">
        Add each account one time, then click the one to use. The logins are kept in this PC's credential store. Close
        Claude in other terminals before you switch, because an open one can put its old login back.
      </p>
      <p className="text-[11px] text-muted leading-snug">
        Sign in for agents: a chat can then send one task to that account, and stay on its own. Say, for example: send this to account 2.
      </p>
    </div>
  );
}
