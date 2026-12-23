/** /ask, the side question: what was asked, the keys of its popup, and where the popup sits.
 *
 *  The popup lives beside the toasts, not in the composer, so it stays up on every tab and in every
 *  workspace while the agent keeps working. `useSide.ask` opens it at once with the question; the
 *  answer lands in it when the backend has one. */
import { create } from "zustand";
import { api } from "../api/client";

export interface SideChat {
  projectId: string;
  agent: string;
  agentName: string;
  rootName: string;
  path: string;
  model: string;
  effort: string;
  mode: string;
  session: string;
  /** a chat that was not started yet: there is no conversation to ask about */
  fresh?: boolean;
}

export interface SideItem {
  id: string;
  question: string;
  answer: string;
  error?: string;
  waiting?: boolean;
  seconds?: number;
}

/** `/ask …` -> the question ("" for a bare /ask), or null when the text is something else. */
export function sideQuestion(text: string): string | null {
  const m = text.trim().match(/^\/ask(?=\s|$)([\s\S]*)$/i);
  return m ? m[1].trim() : null;
}

/** The saved exchanges plus the ones only this window knows (still waiting, or failed). */
export function mergeItems(saved: SideItem[], here: SideItem[]): SideItem[] {
  const known = new Set(saved.map((i) => i.id));
  return [...saved, ...here.filter((i) => !known.has(i.id) && (i.waiting || i.error || i.answer))];
}

export type SideAction = "dismiss" | "cancel" | "up" | "down" | "prev" | "next" | "copy" | "clear" | "type" | "pass";

/** What a key does while the popup is up. The keys are Claude Code's own.
 *  `where` is the place the key was pressed in:
 *    popup     the popup, or nothing at all has the focus
 *    composer  a message box - it keeps its keys; an EMPTY one also lets Space and Enter dismiss
 *    control   a button or link somewhere else - only Escape is ours
 *    other     a terminal, an editor, a search box - nothing is ours */
export function sideKey(e: { key: string; shiftKey?: boolean; ctrlKey?: boolean; metaKey?: boolean; altKey?: boolean },
                       s: { waiting: boolean; where: "popup" | "composer" | "control" | "other"; empty?: boolean }): SideAction {
  if (s.where === "other" || e.ctrlKey || e.metaKey || e.altKey) return "pass";
  if (e.key === "Escape") return s.waiting ? "cancel" : "dismiss";
  if (s.where === "control") return "pass";
  const go = e.key === "Enter" || e.key === " ";
  if (s.where === "composer") return go && s.empty && !s.waiting && !e.shiftKey ? "dismiss" : "pass";
  if (e.key === "ArrowUp") return "up";
  if (e.key === "ArrowDown") return "down";
  if (e.key === "ArrowLeft" && e.shiftKey) return "prev";
  if (e.key === "ArrowRight" && e.shiftKey) return "next";
  if (e.key === "Tab") return e.shiftKey ? "prev" : "next";
  if (!s.waiting) {
    if (go) return "dismiss";
    if (e.key === "[") return "prev";
    if (e.key === "]") return "next";
    if (e.key === "c") return "copy";
    if (e.key === "x") return "clear";
  }
  // a letter that means nothing here is the start of the next message: it goes to the message box
  return e.key.length === 1 && !go ? "type" : "pass";
}

/** The popup sits just above the message box that asked, inside the window. */
export function sidePlace(box: { left: number; top: number; width: number } | null, vw: number, vh: number) {
  const width = Math.min(760, vw - 24, Math.max(box?.width ?? 680, 440));
  const mid = box ? box.left + box.width / 2 : vw / 2;
  const left = Math.max(12, Math.min(vw - 12 - width, mid - width / 2));
  // too little room above it (a card near the top of Mission Control): the bottom of the window
  const above = box && box.top >= 280 && box.top <= vh ? box.top - 10 : vh - 110;
  return { left, width, bottom: vh - above, maxHeight: Math.max(160, Math.min(vh * 0.62, above - 12)) };
}

interface SideState {
  open: boolean;
  chat: SideChat | null;
  items: SideItem[];
  at: number;
  /** the message box that asked: the popup sits above it and gives the focus back to it */
  from: HTMLElement | null;
  ask: (chat: SideChat, question: string, from: HTMLElement | null) => void;
  /** a bare /ask: the newest exchange again. False when there is none. */
  reopen: (chat: SideChat, from: HTMLElement | null) => Promise<boolean>;
  close: () => void;
  step: (by: number) => void;
  clear: () => void;
}

const sameChat = (a: SideChat | null, b: SideChat) =>
  !!a && a.projectId === b.projectId && a.agent === b.agent && a.session === b.session;

const newId = () => "side-" + Date.now().toString(36) + "-" + Math.random().toString(36).slice(2, 10);

export const useSide = create<SideState>((set, get) => ({
  open: false, chat: null, items: [], at: 0, from: null,

  ask(chat, question, from) {
    const id = newId();
    const item: SideItem = { id, question, answer: "", waiting: !chat.fresh,
      error: chat.fresh ? "This chat has no messages yet, so there is nothing to ask about." : undefined };
    const before = sameChat(get().chat, chat) ? get().items : [];
    set({ open: true, chat, from, items: [...before, item], at: before.length });
    if (chat.fresh) return;
    // the earlier ones come from the backend every time: a /clear starts a new conversation under
    // the same chat, and its popup must not list the old one's answers
    api.sideEarlier(chat.projectId, chat.agent, chat.session).then((r) => {
      if (!sameChat(get().chat, chat)) return;
      const now = get();
      const shown = now.items[now.at]?.id;
      const items = mergeItems(r.items, now.items.filter((i) => i.waiting || i.error || i.id === id));
      const at = items.findIndex((i) => i.id === shown);
      set({ items, at: at < 0 ? items.length - 1 : at });
    }).catch(() => {});
    const settle = (patch: Partial<SideItem>) => set((s) => ({
      items: s.items.map((i) => (i.id === id ? { ...i, waiting: false, ...patch } : i)) }));
    api.sideAsk(chat.projectId, { question, id, agent: chat.agent, model: chat.model, effort: chat.effort,
      permission_mode: chat.mode, session: chat.session, path: chat.path })
      .then((r) => settle(r.ok ? { answer: r.answer || "", seconds: r.seconds }
        : { error: r.cancelled ? "Cancelled" : r.error || "No answer came back." }))
      .catch((e) => settle({ error: /not found|404|405|not allowed/i.test(e?.message || "")
        ? "The Studio backend is from before this update. Restart the backend, then ask again."
        : e?.message || "The Studio backend did not answer." }));
  },

  async reopen(chat, from) {
    const r = chat.fresh ? { items: [] as SideItem[] }
      : await api.sideEarlier(chat.projectId, chat.agent, chat.session).catch(() => ({ items: [] as SideItem[] }));
    if (!r.items.length) return false;
    set({ open: true, chat, from, items: r.items, at: r.items.length - 1 });
    return true;
  },

  close() {
    const { items } = get();
    for (const i of items) if (i.waiting) api.sideCancel(i.id).catch(() => {});
    set({ open: false, items: items.filter((i) => !i.waiting && !i.error) });
  },

  step(by) {
    set((s) => ({ at: Math.max(0, Math.min(s.items.length - 1, s.at + by)) }));
  },

  /** Forget the earlier ones; the one on screen stays until it is dismissed. */
  clear() {
    const { chat, items, at } = get();
    if (!chat || !items[at]) return;
    set({ items: [items[at]], at: 0 });
    api.sideClear(chat.projectId, chat.agent, chat.session).catch(() => {});
  },
}));
