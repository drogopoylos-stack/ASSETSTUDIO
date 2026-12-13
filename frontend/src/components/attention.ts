// The one rule behind the "who needs you" reading, kept apart from the component that draws it
// so it can be tested without a browser — the pill imports the store, and the store reads
// localStorage at module load. Nothing here touches storage at module load either.

/** The three states the backend reports, and no more. A fourth would have to be guessed. */
export type AttentionState = "blocked" | "working" | "idle";

/** Is there anything to say?
 *
 *  NOTHING TO REPORT, NOTHING DRAWN. This was a line at the top of the workspace first: always on
 *  screen, and most of the time saying "All quiet" — a permanent row of chrome whose message was
 *  that there was no message. A status line that is always there stops being read. The reading
 *  appearing IS the signal, so it exists only while something is blocked or working.
 */
export function worthShowing(rows: { state: string }[]): boolean {
  return rows.some((r) => r.state === "blocked" || r.state === "working");
}

/** One folder, however it is spelt: the rail, the transcript folder and the backend differ in
 *  slashes and in the case of the drive letter. */
export const seenKey = (p: string) => (p || "").replace(/\\/g, "/").replace(/\/+$/, "").toLowerCase();

/** A question you have already looked at is not news.
 *
 *  The feed stamps its folder every time it reads it while the window is visible (`markSeen`). A
 *  blocked row whose question is no newer than that stamp is shown as quiet. Without this the pill
 *  said "1 needs you" about the very conversation on screen, and went on saying it about one you
 *  had read and chosen not to answer. `at` and `since` come from the backend, the stamps from this
 *  window: both are seconds on the same machine's clock. */
export function unseen<T extends { state: string; path: string; since: number }>(
  rows: T[], at: number, seen: Record<string, number>): T[] {
  return rows.map((r) => (r.state === "blocked" && (seen[seenKey(r.path)] || 0) >= at - r.since
    ? { ...r, state: "idle" } : r));
}

export const SEEN_STORE = "needs-you-seen";
/** Fired after a stamp, so the pill drops a row the moment you open its project. */
export const SEEN_EVENT = "needs-you-seen";

export function readSeen(): Record<string, number> {
  if (typeof localStorage === "undefined") return {};
  try { return JSON.parse(localStorage.getItem(SEEN_STORE) || "{}") || {}; }
  catch { return {}; }
}

const lastStamp: Record<string, number> = {};
const KEEP = 200;   // folders remembered; the oldest stamps go first

/** Stamp a folder as read now. The feed calls this on every read while the window is visible, so
 *  it writes at most once every few seconds per folder. */
export function markSeen(path: string, nowSec = Date.now() / 1000) {
  const k = seenKey(path);
  if (!k || typeof localStorage === "undefined") return;
  if (nowSec - (lastStamp[k] || 0) < 3) return;
  lastStamp[k] = nowSec;
  const m = readSeen();
  m[k] = nowSec;
  const keys = Object.keys(m);
  if (keys.length > KEEP)
    keys.sort((a, b) => m[a] - m[b]).slice(0, keys.length - KEEP).forEach((x) => delete m[x]);
  try { localStorage.setItem(SEEN_STORE, JSON.stringify(m)); } catch { /* full or blocked */ }
  if (typeof window !== "undefined") window.dispatchEvent(new Event(SEEN_EVENT));
}
