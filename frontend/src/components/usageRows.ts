import type { UsageSummary } from "../types";

// How a usage answer becomes meters. Shared by the plan bar (UsageBar.tsx) and the account list
// (ClaudeAccounts.tsx), so an account that is not in use reads the same as the one that is.
export const fmtDur = (s: number) => {
  if (s < 3600) return `${Math.round(s / 60)}m`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ${Math.round((s % 3600) / 60)}m`;
  return `${Math.floor(s / 86400)}d ${Math.floor((s % 86400) / 3600)}h`;
};
export const shortLabel = (key: string) =>
  key === "session" ? "Session (5h)" : key === "weekly" ? "Weekly (7d)"
    : key === "weekly_opus" ? "Opus (7d)" : key === "weekly_sonnet" ? "Sonnet (7d)" : key;
export const tinyLabel = (key: string) =>
  key === "session" ? "5h" : key === "weekly" ? "wk" : shortLabel(key);

/** One meter, whichever list it came from. */
export interface Row { key: string; label: string; short: string; percent: number; reset_seconds: number }

/** Every limit this account has, in one list.
 *
 *  `windows` carries the shared buckets — the 5h session and the weekly total. The PER-MODEL
 *  ones are only in `limits`, and a Fable allowance is exactly that: a separate weekly pot,
 *  half the plan's usage on some accounts, which the bar never showed at all.
 *
 *  It used to be readable only from a pill in the far top-right corner, and that pill did not
 *  show Fable either — it took whichever bucket was FULLEST, so with the session at 9% and
 *  Fable at 0% it read "5h 9%". A meter named after one thing and showing another is worse than
 *  no meter. The scoped buckets are drawn here instead, beside the two they belong with.
 *
 *  A scoped bucket is kept even at 0%: an untouched allowance is a fact worth seeing, and
 *  hiding it is how it became invisible in the first place. */
export function rowsOf(usage: Pick<UsageSummary, "windows" | "limits"> | null | undefined): Row[] {
  const wins = (usage?.windows || []).filter((w) => w.key === "session" || w.key === "weekly" || w.percent > 0);
  const out: Row[] = wins.map((w) => ({
    key: w.key, label: shortLabel(w.key), short: tinyLabel(w.key),
    percent: w.percent, reset_seconds: w.resets_at
      ? Math.max(0, (Date.parse(w.resets_at) - Date.now()) / 1000)
      : w.reset_seconds,
  }));
  const seen = new Set(out.map((r) => r.label.toLowerCase()));
  for (const l of usage?.limits || []) {
    if (!l.model) continue;                       // shared buckets are already above
    const label = `${l.model} (7d)`;
    if (seen.has(label.toLowerCase())) continue;  // the window list already had this model
    seen.add(label.toLowerCase());
    // `windows` gets its countdown from the backend; a scoped bucket carries only the timestamp.
    const secs = l.resets_at ? Math.max(0, (new Date(l.resets_at).getTime() - Date.now()) / 1000) : 0;
    out.push({ key: `scoped:${l.model}`, label, short: l.model.toLowerCase(),
               percent: l.percent, reset_seconds: secs });
  }
  return out;
}
