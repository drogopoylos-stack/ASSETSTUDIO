// WHICH FILES ARE CHANGED, IN THE FILE TREE — the marks VS Code puts beside a name.
//
// A changed file gets a colour and a letter (M modified, U new, A added, R renamed, ! conflict);
// a folder that holds a change gets a dot. The data is the Studio's own `git status` answer, asked
// again every few seconds while the window is visible and whenever the tree itself changes.
//
// Paths are matched by their END. `git status` names a file from the top of the repository, and
// the workspace can be a folder inside it, so "the same file" is the one whose full path ends in
// what git printed. Pure functions below, so they can be checked without a page.

import { createContext, useContext, useEffect, useState } from "react";
import { api } from "../api/client";

export interface GitMarks {
  /** changed files, as git names them (posix, lower case) -> state */
  files: Map<string, string>;
  /** every folder above a changed file, as git names it (posix, lower case) */
  dirs: Set<string>;
}

export const NO_MARKS: GitMarks = { files: new Map(), dirs: new Set() };
export const GitMarksContext = createContext<GitMarks>(NO_MARKS);

const norm = (p: string) => p.replace(/\\/g, "/").replace(/\/+$/, "").toLowerCase();

/** A `git status` file list as marks. At most 3,000 files: a tree cannot show more anyway. */
export function buildMarks(files: { path: string; state: string }[] | undefined): GitMarks {
  const out: GitMarks = { files: new Map(), dirs: new Set() };
  for (const f of (files || []).slice(0, 3000)) {
    let p = norm(f.path.trim().replace(/^"|"$/g, ""));
    if (p.includes(" -> ")) p = p.split(" -> ").pop() || p;          // a rename: the new name
    if (!p) continue;
    if (p.endsWith("/")) p = p.slice(0, -1);
    out.files.set(p, f.state);
    const parts = p.split("/");
    for (let i = 1; i < parts.length; i++) out.dirs.add(parts.slice(0, i).join("/"));
  }
  return out;
}

const ends = (abs: string, rel: string) => abs === rel || abs.endsWith("/" + rel);

/** The state of one tree entry: a file's own state, "dir" for a folder holding changes, or "". */
export function markOf(path: string, isDir: boolean, m: GitMarks): string {
  if (!m.files.size) return "";
  const abs = norm(path);
  if (isDir) {
    for (const d of m.dirs) if (ends(abs, d)) return "dir";
    // An untracked folder is printed by git as one line ending in "/": the folder itself.
    for (const [f, s] of m.files) if (s === "untracked" && ends(abs, f)) return "untracked";
    return "";
  }
  for (const [f, s] of m.files) if (ends(abs, f)) return s;
  return "";
}

/** Letter and colour, as VS Code shows them. */
export function markLook(state: string): { letter: string; cls: string; title: string } | null {
  switch (state) {
    case "modified": return { letter: "M", cls: "text-warn", title: "Changed, not committed" };
    case "untracked": return { letter: "U", cls: "text-ok", title: "New file, not in git yet" };
    case "added": return { letter: "A", cls: "text-ok", title: "Added to the next commit" };
    case "renamed": return { letter: "R", cls: "text-accent", title: "Renamed" };
    case "copied": return { letter: "C", cls: "text-accent", title: "Copied" };
    case "deleted": return { letter: "D", cls: "text-danger", title: "Deleted" };
    case "conflict": return { letter: "!", cls: "text-danger", title: "Merge conflict" };
    case "changed": return { letter: "M", cls: "text-warn", title: "Changed, not committed" };
    case "dir": return { letter: "●", cls: "text-warn/80", title: "Holds changed files" };
    default: return null;
  }
}

/** The marks for one workspace, kept current. `nonce` is the tree's own "something changed". */
export function useGitMarks(root: string | undefined, nonce: number): GitMarks {
  const [marks, setMarks] = useState<GitMarks>(NO_MARKS);
  useEffect(() => {
    if (!root) { setMarks(NO_MARKS); return; }
    let alive = true;
    const load = () => {
      if (document.hidden) return;
      api.gitStatus(root).then((s) => { if (alive) setMarks(s && s.ok ? buildMarks(s.files) : NO_MARKS); })
        .catch(() => { if (alive) setMarks(NO_MARKS); });
    };
    load();
    const iv = window.setInterval(load, 8000);
    const back = () => { if (!document.hidden) load(); };
    document.addEventListener("visibilitychange", back);
    return () => { alive = false; window.clearInterval(iv); document.removeEventListener("visibilitychange", back); };
  }, [root, nonce]);
  return marks;
}

export const useMarks = () => useContext(GitMarksContext);
