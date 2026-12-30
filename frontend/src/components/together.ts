// The to-do list shared with another person's Studio: its calls, and one poll for the whole app.
// The rules live in backend together.py.
import { useEffect } from "react";
import { create } from "zustand";
import { useStore } from "../store/useStore";

export interface TeamTask {
  id: string; text: string; board: string; state: "open" | "doing" | "done"; agent: string; at: number;
  /** written here; meant for this person; already on the other PC; not looked at yet */
  mine: boolean; forMe: boolean; sent: boolean; fresh: boolean;
  pictures: { id: string; here: boolean }[];
  /** where it was sent on this PC. The other person never sees this. */
  run: { path: string; id: string; agent: string } | null;
}
export interface TeamBoard { id: string; name: string; folder: string }
export interface TeamLink {
  id: string; name: string; online: boolean; ended: boolean; folder: string; boards: TeamBoard[]; tasks: TeamTask[];
}
export interface TeamState { name: string; address: string; anywhere: boolean; code_until: number; links: TeamLink[] }
export type TaskChange = Partial<{ text: string; board: string; state: TeamTask["state"]; pictures: string[]; gone: boolean; for_me: boolean }>;

async function call<T>(path = "", body?: unknown, method = body === undefined ? "GET" : "POST"): Promise<T> {
  const raw = body instanceof Blob;
  const r = await fetch("/api/together" + path, body === undefined ? { method } : {
    method, body: raw ? body : JSON.stringify(body), headers: { "Content-Type": raw ? "application/octet-stream" : "application/json" },
  });
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : r.status === 404 ? "Restart the backend once to use this page." : "This did not work.");
  return d as T;
}

export const team = {
  state: () => call<TeamState>(),
  rename: (name: string) => call<TeamState>("/name", { name }),
  code: () => call<{ code: string; until: number }>("/code", {}),
  join: (code: string) => call<{ id: string }>("/join", { code }),
  remove: (link: string) => call<TeamState>("/" + link, undefined, "DELETE"),
  seen: (link: string) => call("/" + link + "/seen", {}),
  board: (link: string, id: string, change: { name?: string; folder?: string; gone?: boolean }) =>
    call<{ id: string }>(`/${link}/board${id ? "/" + id : ""}`, change),
  task: (link: string, id: string, change: TaskChange) => call<{ id: string }>(`/${link}/task${id ? "/" + id : ""}`, change),
  prepare: (link: string, id: string, path: string) => call<{ pictures: string[] }>(`/${link}/task/${id}/prepare`, { path }),
  started: (link: string, id: string, run: { path: string; id: string; agent: string; label: string }) =>
    call(`/${link}/task/${id}/started`, run),
  picture: (id: string) => "/api/together/picture/" + id,
  addPicture: async (file: Blob) => (await call<{ id: string }>("/picture", await small(file))).id,
};

/** A picture the other PC takes: as it is when it fits, else as a smaller JPEG. */
async function small(file: Blob): Promise<Blob> {
  if (file.size < 3_000_000 && /^image\/(png|jpeg|webp|gif)$/.test(file.type)) return file;
  const img = await createImageBitmap(file).catch(() => null);
  if (!img) throw new Error("This file is not a picture.");
  const k = Math.min(1, 2600 / Math.max(img.width, img.height));
  const c = document.createElement("canvas");
  c.width = Math.round(img.width * k); c.height = Math.round(img.height * k);
  const g = c.getContext("2d")!;
  g.fillStyle = "#fff"; g.fillRect(0, 0, c.width, c.height);
  g.drawImage(img, 0, 0, c.width, c.height);
  return new Promise((ok, no) => c.toBlob((b) => (b ? ok(b) : no(new Error("This picture did not work."))), "image/jpeg", 0.88));
}

interface Shared { state: TeamState | null; error: string; load: () => Promise<void> }
let looks = "";
export const useTeam = create<Shared>((set, get) => ({
  state: null, error: "",
  load: async () => {
    try {
      const state = await team.state();
      const look = JSON.stringify(state);
      if (look !== looks || get().error) set({ state, error: "" });       // the same answer draws nothing again
      looks = look;
    } catch (e) { set({ error: String((e as Error).message || e) }); }
  },
}));

export const freshOf = (s: TeamState | null) => (s?.links || []).reduce((n, l) => n + l.tasks.filter((t) => t.fresh && t.forMe).length, 0);

type Bridge = { notify?: (title: string, body: string) => Promise<unknown> };
const told = new Set<string>();

/** Mounted once, in the app: a task can arrive on any page, also while the window is in the back. */
export function useTeamWatch() {
  useEffect(() => {
    let timer = 0, live = true, first = true;
    const tick = async () => {
      await useTeam.getState().load();
      if (!live) return;
      const s = useTeam.getState().state;
      for (const l of s?.links || []) for (const t of l.tasks) {
        if (!t.fresh || !t.forMe || told.has(t.id)) continue;
        told.add(t.id);
        if (first) continue;                       // here already when the Studio opened: the number on the tab says it
        const bridge = (window as unknown as { studioBridge?: Bridge }).studioBridge;
        if (document.hasFocus()) useStore.getState().toast(`${l.name} sent you a task`, "info");
        else void bridge?.notify?.(`${l.name} sent you a task`, t.text.slice(0, 160) || "A picture")?.catch(() => {});
      }
      if (s) first = false;
      timer = window.setTimeout(tick, s?.links.length || useStore.getState().tab === "team" ? 2500 : 30000);
    };
    void tick();
    return () => { live = false; window.clearTimeout(timer); };
  }, []);
}
