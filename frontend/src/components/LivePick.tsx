import { useEffect, useRef, useState } from "react";
import { Camera, Crosshair, ExternalLink, Loader2, Monitor, Play, Radio, RefreshCw, Send, X } from "lucide-react";
import { api, liveStreamWsUrl } from "../api/client";
import { useStore } from "../store/useStore";
import { cls } from "./ui";
import { StreamImg } from "./engine/GameFrame";
import type { EntryInfo } from "../types";

type Source = { id: string; name: string };
type Bridge = {
  inspectWindow: () => Promise<Source | null>;
  inspectFrame: (rect: DOMRectInit) => Promise<string>;
};
const bridge = (window as Window & { studioBridge?: Bridge }).studioBridge;
type Point = { x: number; y: number };
type Mark = { from: Point; to: Point };
type Mode = "Test" | "Agent" | "Window";

function draw(canvas: HTMLCanvasElement, img: HTMLImageElement, mark?: Mark) {
  canvas.width = img.naturalWidth;
  canvas.height = img.naturalHeight;
  const c = canvas.getContext("2d")!;
  c.drawImage(img, 0, 0);
  if (!mark) return;
  const x = mark.from.x * canvas.width, y = mark.from.y * canvas.height;
  const w = mark.to.x * canvas.width - x, h = mark.to.y * canvas.height - y;
  c.beginPath();
  if (Math.min(Math.abs(w), Math.abs(h)) < 6) c.arc(x, y, Math.max(14, canvas.width / 60), 0, Math.PI * 2);
  else c.rect(x, y, w, h);
  c.lineWidth = Math.max(5, canvas.width / 250);
  c.strokeStyle = "#141421";
  c.stroke();
  c.lineWidth *= .62;
  c.strokeStyle = "#ffcf49";
  c.stroke();
}

function localUrl(raw: string) {
  const u = new URL(raw);
  if (!["http:", "https:"].includes(u.protocol) || !["localhost", "127.0.0.1", "[::1]"].includes(u.hostname)
      || u.origin === location.origin) throw new Error("Choose a local app on a different port from Studio.");
  return u.href;
}

export function LivePick({ projectId, rootPath, rootName }: {
  projectId: string; rootPath: string; rootName?: string;
}) {
  const [mode, setMode] = useState<Mode>("Test");
  const [entries, setEntries] = useState<EntryInfo[]>([]);
  const [entry, setEntry] = useState<EntryInfo>();
  const [url, setUrl] = useState("");
  const [address, setAddress] = useState("");
  const [source, setSource] = useState<Source>();
  const [tick, setTick] = useState(0);
  const [agentUrl, setAgentUrl] = useState("");
  const [busy, setBusy] = useState("");
  const [err, setErr] = useState("");
  const [shot, setShot] = useState<HTMLImageElement>();
  const [note, setNote] = useState("");
  const [mark, setMark] = useState<Mark>();
  const [ready, setReady] = useState(false);
  const view = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const video = useRef<HTMLVideoElement>(null);
  const drag = useRef<Point>();
  const attachedView = useRef("");
  const seq = useRef(0);
  const insert = useStore(s => s.insertIntoComposer);
  const toast = useStore(s => s.toast);

  function reset(next: Mode) {
    ++seq.current;
    setMode(next); setErr(""); setBusy(""); setShot(undefined); setMark(undefined);
    setReady(false); setSource(undefined); setAgentUrl(""); setTick(n => n + 1);
  }
  async function openTest(chosen?: EntryInfo, start = false, manual = "") {
    reset("Test");
    setUrl("");
    const id = seq.current;
    setBusy(start ? "Starting server..." : "Finding pages...");
    try {
      if (!chosen && !manual && !start) {
        const r = await api.wsEntries(rootPath);
        if (id !== seq.current) return;
        setEntries(r.entries);
        const saved = localStorage.getItem("inspect-entry:" + rootPath);
        chosen = r.entries.find(e => e.path === saved) || r.entries[0];
      }
      let next = manual || chosen?.dev?.url || "";
      if (start) {
        const dev = await api.wsStartDev(chosen?.project || rootPath);
        if (!dev.ok || !dev.url) throw new Error(dev.error || "No dev server started.");
        next = dev.url;
      } else if (!next && chosen) {
        next = (await api.wsPreviewUrl(chosen.path)).url;
      }
      if (id !== seq.current) return;
      const checked = next ? localUrl(next) : "";
      if (chosen) localStorage.setItem("inspect-entry:" + rootPath, chosen.path);
      setEntry(start && chosen ? { ...chosen, dev: { url: checked } } : chosen); setUrl(checked); setAddress(checked);
    } catch (e: any) { if (id === seq.current) { setUrl(""); setErr(e.message); } }
    finally { if (id === seq.current) setBusy(""); }
  }

  useEffect(() => {
    openTest();
    return () => { ++seq.current; };
  }, [rootPath]);

  // A dev server owns hot reload. A plain HTML entry needs a reload on save.
  useEffect(() => {
    if (mode !== "Test" || !entry || entry.dev.url || !url || shot) return;
    let last = entry.mtime;
    let alive = true;
    const timer = window.setInterval(async () => {
      if (document.hidden) return;
      const st = await api.wsStat(entry.path).catch(() => null);
      if (alive && st && last !== st.mtime) {
        last = st.mtime;
        setTick(n => n + 1);
      }
    }, 1700);
    return () => { alive = false; clearInterval(timer); };
  }, [mode, entry, url, shot]);

  async function agentView() {
    reset("Agent");
    const id = seq.current;
    setBusy("Connecting...");
    try {
      const o = await api.liveOpen(rootPath);
      if (id !== seq.current) return;
      if (o.error || o.ok === false) throw new Error(o.error || o.hint || "This workspace has no live browser tab.");
      setAgentUrl(liveStreamWsUrl(rootPath, { fps: 12, max_w: 1600, n: id }));
    } catch (e: any) { if (id === seq.current) setErr(e.message); }
    finally { if (id === seq.current) setBusy(""); }
  }
  useEffect(() => {
    if (!agentUrl || ready) return;
    const t = setTimeout(() => setErr("No frames received. Check the live link or switch to Test."), 9000);
    return () => clearTimeout(t);
  }, [agentUrl, ready]);

  async function chooseWindow() {
    try {
      const picked = await bridge?.inspectWindow();
      if (picked) { reset("Window"); setSource(picked); }
    } catch (e: any) { setErr(e.message); }
  }
  useEffect(() => {
    if (!source) return;
    let closed = false;
    let stream: MediaStream | undefined;
    const el = video.current!;
    const stop = () => stream?.getTracks().forEach(t => t.stop());
    const fail = () => {
      if (closed) return;
      setReady(false); setSource(undefined); setErr("Window closed or unavailable. Choose a running window.");
    };
    const constraints = { mandatory: { chromeMediaSource: "desktop", chromeMediaSourceId: source.id,
      maxFrameRate: 24, maxWidth: 1920 } } as MediaTrackConstraints;
    navigator.mediaDevices.getUserMedia({ audio: false, video: constraints }).then(s => {
      stream = s;
      if (closed) { stop(); return; }
      s.getVideoTracks()[0].onended = fail;
      el.srcObject = s;
      return el.play();
    }).catch(fail);
    const hide = () => { if (document.hidden) {setSource(undefined); setReady(false);} };
    document.addEventListener("visibilitychange", hide);
    return () => {
      closed = true; stop(); el.srcObject = null;
      document.removeEventListener("visibilitychange", hide);
    };
  }, [source]);

  async function freeze() {
    const id = seq.current;
    setErr(""); setBusy("Capturing...");
    try {
      const img = new Image();
      if (mode === "Test") {
        if (!bridge?.inspectFrame) throw new Error("Use Agent view to capture in a browser, or restart the desktop app.");
        const { x, y, width, height } = view.current!.getBoundingClientRect();
        img.src = await bridge.inspectFrame({ x, y, width, height });
      } else {
        const media = mode === "Window" ? video.current! : view.current!.querySelector("img")!;
        const tmp = document.createElement("canvas");
        tmp.width = media instanceof HTMLVideoElement ? media.videoWidth : media.naturalWidth;
        tmp.height = media instanceof HTMLVideoElement ? media.videoHeight : media.naturalHeight;
        tmp.getContext("2d")!.drawImage(media, 0, 0);
        img.src = tmp.toDataURL();
      }
      attachedView.current = mode === "Test" ? url.split(/[?#]/)[0] : mode === "Window" ? source?.name || "" : "agent browser";
      await img.decode();
      if (id === seq.current) { setShot(img); setMark(undefined); }
    } catch (e: any) { if (id === seq.current) setErr(e.message || "Capture failed."); }
    finally { if (id === seq.current) setBusy(""); }
  }
  useEffect(() => { if (shot && canvas.current) draw(canvas.current, shot, mark); }, [shot, mark]);
  function point(e: React.PointerEvent<HTMLCanvasElement>) {
    const r = e.currentTarget.getBoundingClientRect();
    const clamp = (n: number) => Math.max(0, Math.min(1, n));
    return { x: clamp((e.clientX - r.left) / r.width), y: clamp((e.clientY - r.top) / r.height) };
  }
  async function attach() {
    if (!canvas.current || !shot) return;
    const id = seq.current;
    setBusy("Attaching...");
    try {
      const blob = await new Promise<Blob | null>(resolve => canvas.current!.toBlob(resolve, "image/png"));
      if (!blob) throw new Error("Could not encode the screenshot.");
      const where = attachedView.current;
      let text = "Inspect screenshot of " + (where || rootName) + " (" + shot.width + " x " + shot.height + ").";
      if (mark) {
        const x = (mark.from.x + mark.to.x) / 2, y = (mark.from.y + mark.to.y) / 2;
        text += " Yellow mark centered at " + Math.round(100*x) + "% across, " + Math.round(100*y) + "% down.";
        if (mode === "Agent") {
          const picked = await api.livePick({ project: rootPath, x, y, shot: false }).catch(() => null);
          if (picked?.ok && picked.prompt) text += "\nLive element at this point when attached\n" + picked.prompt;
        }
      }
      const upload = await api.wsUploadImage(rootPath, blob, "inspect.png");
      if (id !== seq.current) return;
      insert(projectId, text + (note.trim() ? "\nRequested change: " + note.trim() : ""), upload.path);
      toast("Screenshot added to your chat draft", "ok");
      setShot(undefined); setNote(""); setErr("");
    } catch (e: any) { if (id === seq.current) setErr(e.message); }
    finally { if (id === seq.current) setBusy(""); }
  }


  const button = "inline-flex items-center gap-1.5 rounded-md px-2 py-1.5 hover:bg-panel2 disabled:opacity-50";
  return (
    <div className="h-full min-h-0 flex flex-col bg-bg">
      <div className="shrink-0 flex items-center flex-wrap gap-1 p-1.5 border-b border-line bg-panel text-xs">
        {shot ? <>
          <Crosshair size={15} className="text-brand ml-1" />
          <span className="text-muted">Click to circle or drag a box</span>
          <button className={cls(button, "ml-auto")} disabled={!!busy} onClick={() => setMark(undefined)}>Clear mark</button>
          <button className={button} disabled={!!busy} onClick={() => {setShot(undefined); setErr("");}}><X size={14} /> Back to live</button>
        </> : <>
          <button className={cls(button, mode === "Test" && "bg-brand/15 text-brand")}
            onClick={() => openTest(entry, false, url)}><Play size={13} /> Test</button>
          <button className={cls(button, mode === "Agent" && "bg-brand/15 text-brand")} onClick={agentView}><Radio size={13} /> Agent</button>
          {bridge?.inspectWindow && <button className={cls(button, mode === "Window" && "bg-brand/15 text-brand")}
            onClick={chooseWindow}><Monitor size={13} /> Window</button>}
          <span className="flex-1" />
          {mode === "Window" && <button className={button} onClick={() => openTest(entry, false, url)}>Stop</button>}
          {mode === "Test" && url && <button className={button} title="Open in browser" onClick={() => api.wsOpenUrl(url).catch(e => setErr(e.message))}><ExternalLink size={14} /></button>}
          {mode !== "Window" && <button className={button} title="Reload view" onClick={() => mode === "Test" ? openTest(entry, false, url) : agentView()}><RefreshCw size={14} /></button>}
          <button className={cls(button, "text-brand bg-brand/10")} disabled={!!busy || !ready} onClick={freeze}><Camera size={14} /> Mark up</button>
        </>}
      </div>
      {!shot && mode === "Test" && (
        <form className="flex items-center gap-1 p-1.5 border-b border-line text-xs" onSubmit={e => { e.preventDefault(); openTest(undefined, false, address); }}>
          <select aria-label="Workspace pages" className="input !py-1 max-w-[36%] min-w-0" value={entry?.path || ""}
            onChange={e => openTest(entries.find(row => row.path === e.target.value))}>
            <option value="">Find pages</option>
            {entries.map(row => <option key={row.path} value={row.path}>{row.rel}</option>)}
          </select>
          <input aria-label="Local preview URL" value={address} onChange={e => setAddress(e.target.value)}
            className="input !py-1 flex-1 min-w-0" placeholder="http://localhost:5173" />
          <button className={button} type="submit">Go</button>
          {(entry?.dev.script || !url) && <button type="button" className={cls(button, "text-brand")}
            disabled={!!busy} onClick={() => openTest(entry, true)}>Start dev</button>}
        </form>
      )}
      {!shot && source && <div className="text-xs text-muted truncate px-3 py-1">{source.name} · Test in the original window</div>}
      {busy && <div className="flex items-center gap-2 p-2 text-xs text-muted"><Loader2 size={13} className="animate-spin" />{busy}</div>}
      {err && <div className="text-xs text-warn p-2 break-words">{err}</div>}
      <div className="flex-1 min-h-0 relative overflow-hidden bg-black/30">
        <div ref={view} className={cls("absolute inset-0", shot && "invisible")}>
          {mode === "Test" && url && <iframe key={tick} title="Test workspace" src={url} onLoad={() => setReady(true)}
            sandbox="allow-scripts allow-same-origin allow-forms allow-pointer-lock allow-modals" allow="fullscreen; gamepad; autoplay"
            className="w-full h-full border-0 bg-white" />}
          {mode === "Agent" && agentUrl && <StreamImg key={agentUrl} url={agentUrl} title="Live agent browser"
            onLoad={() => {setReady(true); setErr("");}} />}
          {mode === "Window" && source && <video ref={video} className="h-full w-full object-contain" muted playsInline onPlaying={() => setReady(true)} />}
          {!busy && !ready && <div className="absolute inset-0 pointer-events-none flex items-center justify-center">
            <div className="text-center max-w-sm p-4 text-xs text-muted leading-relaxed">
              {mode === "Test" && !url ? "Pick a page, enter a local address, or choose Window for a running desktop app." :
                mode === "Window" && !source ? "Choose a window to resume." : "Waiting for the live view..."}
            </div>
          </div>}
        </div>
        {shot && <div className="absolute inset-0 flex items-center justify-center">
          <canvas ref={canvas} className="max-w-full max-h-full cursor-crosshair touch-none"
            onPointerDown={e => {
              if (busy) return;
              e.currentTarget.setPointerCapture(e.pointerId);
              drag.current = point(e); setMark({ from: drag.current, to: drag.current });
            }}
            onPointerMove={e => { if (drag.current) setMark({ from: drag.current, to: point(e) }); }}
            onPointerUp={e => { if (drag.current) setMark({ from: drag.current, to: point(e) }); drag.current = undefined; }}
            onPointerCancel={() => { drag.current = undefined; }} />
        </div>}
      </div>
      {shot && <form className="flex items-center p-2 border-t border-line gap-2" onSubmit={e => {e.preventDefault(); attach();}}>
        <input className="input min-w-0 flex-1 text-xs" placeholder="What should change here?" aria-label="Requested change"
          value={note} onChange={e => setNote(e.target.value)} />
        <button className="btn-primary text-xs" disabled={!!busy}><Send size={13} /> Add to chat</button>
      </form>}
    </div>
  );
}
