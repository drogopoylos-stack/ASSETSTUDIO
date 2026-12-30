// One short name for a model id, wherever the Studio shows one.
//
// It lived inside ModelBadge.tsx until Opus 5.5 shipped and showed why it belongs in a file with a
// test: the rules are SUBSTRING rules read in order, so `opus-5` also matches `claude-opus-5-5` and
// the badge called the new model "Opus 5". Longer ids come first now, and `models.test.ts` walks
// every id the picker can send, with and without the `[1m]` suffix the backend adds.

export function friendlyModel(id: string): string {
  const m = (id || "").toLowerCase();
  if (!m) return "";
  if (m.includes("opus-5-6") || m.includes("opus-5.6")) return "Opus 5.6";
  if (m.includes("opus-5-5") || m.includes("opus-5.5")) return "Opus 5.5";
  if (m.includes("opus-5")) return "Opus 5";
  if (m.includes("opus-4-8") || m.includes("opus-4.8")) return "Opus 4.8";
  if (m.includes("opus")) return "Opus";
  // The same trap again with Sonnet 5.5 (2026-10-08): `sonnet-5` matched it and an agent card said
  // "Sonnet 5" over an agent that ran on claude-sonnet-5-5.
  if (m.includes("sonnet-5-6") || m.includes("sonnet-5.6")) return "Sonnet 5.6";
  if (m.includes("sonnet-5-5") || m.includes("sonnet-5.5")) return "Sonnet 5.5";
  if (m.includes("sonnet-5")) return "Sonnet 5";
  if (m.includes("sonnet-4-6") || m.includes("sonnet-4.6")) return "Sonnet 4.6";
  if (m.includes("sonnet")) return "Sonnet";
  if (m.includes("haiku-4-5") || m.includes("haiku-4.5")) return "Haiku 4.5";
  if (m.includes("haiku")) return "Haiku";
  if (m.includes("fable-5-2") || m.includes("fable-5.2")) return "Fable 5.2";
  if (m.includes("fable-5-1") || m.includes("fable-5.1")) return "Fable 5.1";
  if (m.includes("mythos-5-2")) return "Mythos 5.2";
  if (m.includes("mythos-5-1")) return "Mythos 5.1";
  if (m.includes("mythos")) return "Mythos 5";
  if (m.includes("fable")) return "Fable 5";
  // Codex: gpt-6.1-sol -> GPT-6.1 Sol, gpt-6-astra -> GPT-6 Astra, gpt-5.5 -> GPT-5.5
  const g = /^gpt-(\d+(?:\.\d+)?)(?:-(.+))?$/.exec(m);
  if (g) return `GPT-${g[1]}${g[2] ? " " + g[2].split("-").map((w) => w.charAt(0).toUpperCase() + w.slice(1)).join(" ") : ""}`;
  return id.replace(/^claude-/, "").replace(/-/g, " ");
}
