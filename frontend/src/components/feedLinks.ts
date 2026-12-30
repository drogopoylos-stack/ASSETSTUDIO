// The chat's link rules that need no React: which written paths are links, and where a bare
// name written in an answer can be. Kept apart from SessionFeed.tsx so tests/feedlinks.test.ts
// can check them on real examples.

import type { FeedEvent } from "../types";

export const FILE_EXTS = "png|jpe?g|gif|webp|svg|ico|bmp|glb|gltf|fbx|obj|stl|blend|mp4|webm|mp3|wav|ogg|md|json|jsonl|tsx|ts|jsx|js|mjs|cjs|py|css|scss|html?|txt|ya?ml|toml|ps1|bat|sh|csv|sql|gd|cs|cpp|hpp|glsl|vue|svelte|zip";
export const ABS_FILE_RE = new RegExp(String.raw`(?<![\w.\\/-])(?:[A-Za-z]:[\\/]|/[a-z]/)(?:[^\\/:*?"<>|\r\n\x60']+[\\/])*[^\\/:*?"<>|\r\n\x60'\s]+\.(?:${FILE_EXTS})\b`, "gi");
export const HOME_DIR = /^(?:~[\\/])?(?:downloads|desktop|documents|pictures|videos|music|onedrive)(?:[\\/]|$)/i;
export const FOLDER_ONE = /^(?!.*\s[-/][A-Za-z])(?:[A-Za-z]:[\\/]|(?:~[\\/])?(?:downloads|desktop|documents|pictures|videos|music|onedrive)[\\/])[^:*?"<>|\r\n]*$/i;
export const NAME_ONE = /^(?!\d+$)[\w.\-()&]{2,60}(?:[\\/][\w.\-()& ]{1,60}){0,3}[\\/]?$/;

// `cd "C:\x\y"`, `cd /c/x/y && ...`: the folder a command worked in. An agent that renders into a
// folder after a cd names its files bare; this is the folder they are in.
export const CD_RE = /(?:^|[;&|\n]\s*|\s)cd\s+(?:"([^"]+)"|'([^']+)'|([^\s;&|]+))/g;
export const gitBash = (p: string) => p.replace(/^\/([a-z])\//i, (_s, d: string) => d.toUpperCase() + ":/");
export function pathsSeen(events: FeedEvent[]): { files: string[]; dirs: string[] } {
  const files: string[] = [];
  const dirs: string[] = [];
  const seenF = new Set<string>();
  const seenD = new Set<string>();
  const addDir = (d: string) => {
    const k = d.replace(/\\/g, "/").replace(/\/+$/, "").toLowerCase();
    if (k.length > 3 && !seenD.has(k) && dirs.length < 40) { seenD.add(k); dirs.push(d.replace(/[\\/]+$/, "")); }
  };
  for (let i = events.length - 1; i >= 0 && files.length < 600; i--) {
    const e = events[i];
    if (e.kind !== "tool" && e.kind !== "result" && e.kind !== "text") continue;
    const src = [e.subtitle, e.command, e.title, e.kind === "text" ? e.text : (e.text || "").slice(0, 8000)]
      .filter(Boolean).join("\n");
    for (const m of src.matchAll(CD_RE)) {
      const d = gitBash((m[1] || m[2] || m[3] || "").trim());
      if (/^[A-Za-z]:[\\/]/.test(d)) addDir(d);
    }
    for (const m of src.matchAll(ABS_FILE_RE)) {
      // Git Bash writes C:\x as /c/x.
      const p = gitBash(m[0]).replace(/[.,;:)\]]+$/, "");
      const k = p.replace(/\\/g, "/").toLowerCase();
      if (!seenF.has(k)) { seenF.add(k); files.push(p); addDir(p.replace(/[\\/][^\\/]*$/, "")); }
    }
  }
  return { files, dirs };
}
