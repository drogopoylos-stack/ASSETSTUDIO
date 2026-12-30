import { Suspense, lazy, useEffect, useLayoutEffect, useRef, useState } from "react";
import { Loader2, X } from "lucide-react";
import { sideKey, sidePlace, useSide } from "./sideAsk";
import { cls } from "./ui";

// The question shows at once; only the answer needs the chat's renderer, and that chunk is
// already loaded wherever a chat is.
const ChatMarkdown = lazy(() => import("./SessionFeed").then((m) => ({ default: m.ChatMarkdown })));

const COMPOSER = ".composer-field textarea";
const SHOWN = 5;          // earlier questions listed above the answer, as in Claude Code

/** The /ask popup. Not a modal: nothing behind it is blocked, and the agent keeps working. */
export default function SideOverlay() {
  const open = useSide((s) => s.open);
  return open ? <Popup /> : null;
}

function Popup() {
  const { chat, items, at, from, close, step, clear } = useSide();
  const item = items[at];
  const box = useRef<HTMLDivElement>(null);
  const body = useRef<HTMLDivElement>(null);
  const [copied, setCopied] = useState(false);
  const [place, setPlace] = useState(() => sidePlace(rectOf(from), window.innerWidth, window.innerHeight));

  // Enter was just pressed in the message box, so the next key belongs to the popup.
  useEffect(() => { box.current?.focus({ preventScroll: true }); }, [item?.id]);
  useEffect(() => { body.current?.scrollTo(0, 0); setCopied(false); }, [item?.id, item?.answer]);

  // Stay above the message box: it grows as you type, and the panes move.
  useLayoutEffect(() => {
    const move = () => {
      const r = rectOf(from);
      if (r) setPlace(sidePlace(r, window.innerWidth, window.innerHeight));
      else setPlace((p) => ({ ...p, left: Math.max(12, Math.min(p.left, window.innerWidth - 12 - p.width)) }));
    };
    move();
    window.addEventListener("resize", move);
    const row = from?.closest(".composer-row");
    const ro = row ? new ResizeObserver(move) : null;
    if (row) ro!.observe(row);
    return () => { window.removeEventListener("resize", move); ro?.disconnect(); };
  }, [from]);

  const dismiss = () => {
    const had = !!box.current?.contains(document.activeElement) || document.activeElement === document.body;
    close();
    if (had) composerOf(from)?.focus({ preventScroll: true });
  };
  const copy = () => {
    if (!item?.answer) return;
    navigator.clipboard?.writeText(item.answer).then(() => setCopied(true)).catch(() => {});
  };

  // Capture, on the window: Escape must reach the popup before anything that stops an agent or
  // closes a panel, and the popup must hear keys when nothing at all has the focus.
  const act = useRef<(e: KeyboardEvent) => void>(() => {});
  act.current = (e) => {
    const el = document.activeElement as HTMLElement | null;
    const mine = !el || el === document.body || !!box.current?.contains(el);
    const message = !mine && el!.matches(COMPOSER);
    const where = mine ? "popup" : message ? "composer"
      : el!.matches("button, a, summary, [role=button], [role=tab]") ? "control" : "other";
    const what = sideKey(e, { where, waiting: !!item?.waiting, empty: message && !(el as HTMLTextAreaElement).value });
    if (what === "pass") return;
    if (what === "type") { composerOf(from)?.focus({ preventScroll: true }); return; }   // the letter lands there
    // a button of the popup itself keeps its own Enter and Space
    if (what === "dismiss" && e.key !== "Escape" && mine && el?.matches("button, a")) return;
    e.preventDefault(); e.stopPropagation();
    if (what === "dismiss" || what === "cancel") dismiss();
    else if (what === "up" || what === "down") body.current?.scrollBy(0, what === "up" ? -60 : 60);
    else if (what === "prev" || what === "next") step(what === "prev" ? -1 : 1);
    else if (what === "copy") copy();
    else if (what === "clear") clear();
  };
  useEffect(() => {
    const on = (e: KeyboardEvent) => act.current(e);
    window.addEventListener("keydown", on, true);
    return () => window.removeEventListener("keydown", on, true);
  }, []);

  if (!chat || !item) return null;
  const older = items.slice(0, at);
  const listed = older.slice(-SHOWN);
  const hidden = older.length - listed.length;
  return (
    <div ref={box} tabIndex={-1} role="dialog" aria-label="Side question" aria-busy={!!item.waiting}
      className="side-popup fixed z-[70] card flex flex-col outline-none animate-in !border-accent/50 shadow-2xl"
      style={{ left: place.left, width: place.width, bottom: place.bottom, maxHeight: place.maxHeight }}>
      <div className="flex items-center gap-2 px-3 pt-2 pb-1 text-[11px] text-muted shrink-0">
        <span className="text-accent font-semibold">/ask</span>
        <span className="truncate">{chat.agentName}{chat.rootName ? ` · ${chat.rootName}` : ""}</span>
        <span className="ml-auto shrink-0">{items.length > 1 ? `${at + 1} of ${items.length}` : ""}</span>
        <button className="shrink-0 hover:text-text" onClick={dismiss}
          title={item.waiting ? "Cancel this question (Esc)" : "Dismiss (Esc)"}
          aria-label={item.waiting ? "Cancel this question" : "Dismiss"}><X size={14} /></button>
      </div>
      <div ref={body} className="px-3 pb-2 overflow-y-auto min-h-0 text-sm">
        {hidden > 0 && <div className="text-[11px] text-muted/60">{hidden} earlier</div>}
        {listed.map((o, i) => (
          <button key={o.id} className="block w-full text-left truncate text-xs text-muted/70 hover:text-text leading-5"
            title="Show this answer" onClick={() => step(hidden + i - at)}>{o.question}</button>
        ))}
        <div className="font-semibold text-text whitespace-pre-wrap break-words mt-0.5">{item.question}</div>
        <div className="mt-1.5 break-words">
          {item.waiting ? (
            <span className="inline-flex items-center gap-2 text-muted"><Loader2 size={13} className="animate-spin" /> Answering…</span>
          ) : item.error ? <span className="text-danger">{item.error}</span> : (
            <Suspense fallback={<div className="whitespace-pre-wrap">{item.answer}</div>}>
              <ChatMarkdown text={item.answer} projectId={chat.projectId} path={chat.path} />
            </Suspense>
          )}
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-x-3 px-3 py-1.5 border-t border-line text-[11px] text-muted shrink-0">
        {item.waiting ? <span>Esc to cancel</span> : <>
          <span>Space, Enter or Esc to dismiss</span>
          <span>↑↓ scroll</span>
          {items.length > 1 && <span>Shift+←→ other answers</span>}
          {item.answer && <button className={cls("hover:text-text", copied && "text-ok")} onClick={copy}>{copied ? "copied" : "c copy"}</button>}
          {older.length > 0 && <button className="hover:text-text" onClick={clear}>x clear earlier</button>}
        </>}
      </div>
    </div>
  );
}

function composerOf(from: HTMLElement | null): HTMLElement | null {
  return from?.isConnected ? from : document.querySelector<HTMLElement>(COMPOSER);
}

/** The message box that asked, while it is on screen (another tab unmounts it). */
function rectOf(from: HTMLElement | null) {
  if (!from?.isConnected) return null;
  const r = (from.closest(".composer-row") || from).getBoundingClientRect();
  return r.width ? r : null;
}
