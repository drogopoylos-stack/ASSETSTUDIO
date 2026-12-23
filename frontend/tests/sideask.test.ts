// /ask is a question in its own popup. Three things must hold: the composer knows a /ask from a
// message, the popup's keys are Claude Code's and never eat a message being typed, and the popup
// stays inside the window wherever the message box is.
//
// Run: npm run test:sideask

import { sideKey, sidePlace, sideQuestion, mergeItems, useSide } from "../src/components/sideAsk";
import type { SideChat } from "../src/components/sideAsk";
import { api } from "../src/api/client";

let pass = 0;
const fails: string[] = [];
function ok(name: string, cond: boolean, extra: unknown = "") {
  if (cond) { pass++; return; }
  fails.push(name + (extra !== "" ? "  <- " + JSON.stringify(extra) : ""));
}

// ---- what counts as a /ask
ok("a question", sideQuestion("/ask what is X?") === "what is X?");
ok("capitals and more than one line", sideQuestion("  /ASK\nline one\nline two ") === "line one\nline two");
ok("bare", sideQuestion("/ask") === "" && sideQuestion("/ask  ") === "");
ok("not a /ask", sideQuestion("/askx hi") === null && sideQuestion("hi /ask x") === null && sideQuestion("/ask-notes") === null);

// ---- keys
const k = (key: string, s: Partial<Parameters<typeof sideKey>[1]> = {}, mod = {}) =>
  sideKey({ key, ...mod }, { waiting: false, where: "popup", ...s });
for (const key of [" ", "Enter", "Escape"]) ok(`${key} dismisses`, k(key) === "dismiss");
ok("Esc cancels while it waits", k("Escape", { waiting: true }) === "cancel");
ok("Space and Enter wait for the answer", k(" ", { waiting: true }) === "pass" && k("Enter", { waiting: true }) === "pass");
ok("scroll", k("ArrowUp") === "up" && k("ArrowDown") === "down");
ok("step", k("ArrowLeft", {}, { shiftKey: true }) === "prev" && k("ArrowRight", {}, { shiftKey: true }) === "next"
  && k("[") === "prev" && k("]") === "next" && k("Tab") === "next" && k("Tab", {}, { shiftKey: true }) === "prev");
ok("copy and clear", k("c") === "copy" && k("x") === "clear");
ok("another letter starts the next message", k("h") === "type" && k("c", { waiting: true }) === "type");
ok("shortcuts stay shortcuts", k("c", {}, { ctrlKey: true }) === "pass" && k("F5") === "pass" && k("Shift") === "pass");
ok("a message being typed keeps its keys", ["a", " ", "Enter", "ArrowUp", "c", "x", "Tab"]
  .every((key) => k(key, { where: "composer" }) === "pass"));
ok("an empty message box lets go", k(" ", { where: "composer", empty: true }) === "dismiss"
  && k("Enter", { where: "composer", empty: true }) === "dismiss" && k("c", { where: "composer", empty: true }) === "pass");
ok("Esc in the message box is the popup's", k("Escape", { where: "composer" }) === "dismiss"
  && k("Escape", { where: "composer", waiting: true }) === "cancel");
ok("a button elsewhere keeps Enter", k("Enter", { where: "control" }) === "pass" && k("Escape", { where: "control" }) === "dismiss");
ok("a terminal keeps everything", ["Escape", "Enter", " ", "c"].every((key) => k(key, { where: "other" }) === "pass"));

// ---- place
for (const [box, vw, vh] of [[{ left: 1100, top: 900, width: 700 }, 1920, 1040], [{ left: 0, top: 700, width: 260 }, 1280, 800],
  [{ left: 900, top: 40, width: 300 }, 1280, 800], [null, 1280, 800], [{ left: 300, top: 500, width: 90 }, 420, 640]] as const) {
  const p = sidePlace(box, vw, vh);
  const top = vh - p.bottom - p.maxHeight;
  ok("inside the window", p.left >= 12 && p.left + p.width <= vw - 11 && top >= 0 && p.bottom >= 0, { box, p, top });
}
ok("just above the message box", sidePlace({ left: 600, top: 900, width: 700 }, 1920, 1040).bottom === 150);

// ---- the exchanges
const row = (id: string, more = {}) => ({ id, question: id, answer: "a", ...more });
ok("saved and waiting ones are joined once", mergeItems([row("1"), row("2")], [row("2"), row("3", { answer: "", waiting: true })])
  .map((i) => i.id).join() === "1,2,3");

// ---- the store: opens before anything answers, cancels what it stops waiting for
const chat: SideChat = { projectId: "p", agent: "claude", agentName: "Claude", rootName: "r", path: "", model: "default",
  effort: "default", mode: "default", session: "" };
const tick = () => new Promise((r) => setTimeout(r, 0));
let saved: ReturnType<typeof row>[] = [row("old1"), row("old2")];
let answer: (v: any) => void = () => {};
const cancelled: string[] = [];
let asks = 0;
Object.assign(api, {
  sideEarlier: async () => ({ session: "s", items: saved }),
  sideAsk: () => { asks++; return new Promise((r) => { answer = r; }); },
  sideCancel: async (id: string) => { cancelled.push(id); return { ok: true }; },
  sideClear: async () => { saved = []; return { ok: true }; },
});
const S = () => useSide.getState();
S().ask(chat, "now?", null);
ok("open at once, with the question", S().open && S().items[S().at].question === "now?" && !!S().items[S().at].waiting);
await tick();
ok("the earlier ones appear above it", S().items.length === 3 && S().at === 2 && S().items[2].question === "now?", S().items);
answer({ ok: true, answer: "yes", seconds: 1 });
await tick();
ok("the answer lands", S().items[2].answer === "yes" && !S().items[2].waiting);
S().step(-1); S().step(-5);
ok("stepping stops at the ends", S().at === 0);
S().step(9);
S().clear();
ok("clear keeps the one on screen", S().items.length === 1 && S().items[0].answer === "yes");
S().close();
ok("nothing to cancel after an answer", !S().open && cancelled.length === 0);
S().ask(chat, "slow?", null);
const id = S().items[S().at].id;
S().close();
ok("closing while it waits cancels it", cancelled[0] === id && !S().items.some((i) => i.waiting));
answer({ ok: false, cancelled: true });
await tick();
ok("a late reply does not open it again", !S().open);
ok("bare /ask with nothing to show", (await S().reopen(chat, null)) === false && !S().open);
saved = [row("z1"), row("z2")];
ok("bare /ask shows the newest", (await S().reopen(chat, null)) && S().open && S().items[S().at].id === "z2");
const before = asks;
S().ask({ ...chat, session: "x", fresh: true }, "hm?", null);
ok("a chat not started asks nobody", asks === before && /no messages yet/.test(S().items[S().at].error || ""));
ok("another chat does not show this one's answers", S().items.length === 1);

console.log(`side: ${pass} passed, ${fails.length} failed`);
for (const f of fails) console.log("  FAIL " + f);
if (fails.length) process.exit(1);
