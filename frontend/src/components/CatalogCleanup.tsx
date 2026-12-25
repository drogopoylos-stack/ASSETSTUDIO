import { useCallback, useEffect, useState } from "react";
import { ArrowLeft, Box, RotateCw, Trash2, Undo2 } from "lucide-react";
import { api, assetFileUrl } from "../api/client";
import { useStore } from "../store/useStore";
import type { Asset, CatalogCleanup as Data, TrashItem } from "../types";
import { cls, Empty, humanBytes, Section, Spinner, timeAgo } from "./ui";

// What nothing uses (backend catalog_scan.py). Nothing leaves the disk here except by "Delete for
// good": the rest goes to data/trash and comes back with one click.
export default function CatalogCleanup({ onClose }: { onClose: () => void }) {
  const toast = useStore((s) => s.toast);
  const [data, setData] = useState<Data | null>(null);
  const [trash, setTrash] = useState<{ items: TrashItem[]; bytes: number } | null>(null);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const [d, t] = await Promise.all([api.catalogCleanup(), api.catalogTrash()]);
      setData(d);
      setTrash(t);
      setPicked((p) => new Set([...p].filter((id) => d.assets.some((a) => a.id === id))));
    } catch (e: any) {
      useStore.getState().toast(`Failed to load the clean-up list: ${e.message}`, "danger");
    }
  }, []);
  useEffect(() => { void load(); }, [load]);
  const scanning = !!data?.scan.running;
  useEffect(() => {
    if (!scanning) return;
    const t = setInterval(() => void load(), 3000);
    return () => clearInterval(t);
  }, [scanning, load]);

  async function run(work: () => Promise<string>) {
    setBusy(true);
    try {
      toast(await work(), "ok");
      await load();
    } catch (e: any) {
      toast(e.message, "danger");
    } finally {
      setBusy(false);
    }
  }
  const toggle = (id: string) => setPicked((p) => {
    const n = new Set(p);
    if (!n.delete(id)) n.add(id);
    return n;
  });

  const assets = data?.assets ?? [];
  const jobs = data?.failed_jobs ?? [];
  const items = trash?.items ?? [];
  const pickedBytes = assets.filter((a) => picked.has(a.id)).reduce((n, a) => n + a.size_bytes, 0);

  return (
    <div className="space-y-4">
      <div className="flex items-center gap-2">
        <button className="btn-ghost" onClick={onClose}><ArrowLeft size={15} /> Catalog</button>
        <h2 className="text-lg font-semibold mr-auto">Clean-up</h2>
        <button className="btn-ghost" disabled={scanning || busy}
          onClick={() => run(async () => { await api.catalogScan(0); return "Checking what is still in use"; })}>
          {scanning ? <Spinner size={15} /> : <RotateCw size={15} />} {scanning ? "Checking the projects…" : "Check again"}
        </button>
      </div>

      <Section title={`No use found (${assets.length})`}
        desc={"Older than a week, and no project, note or job names it or holds a copy. A good or bad reference is never listed."
          + (data?.scan.finished ? ` Checked ${timeAgo(data.scan.finished)}.` : "")}
        right={assets.length > 0 ? (
          <div className="flex gap-2">
            <button className="btn-ghost text-xs"
              onClick={() => setPicked(picked.size === assets.length ? new Set() : new Set(assets.map((a) => a.id)))}>
              {picked.size === assets.length ? "Select none" : "Select all"}
            </button>
            <button className="btn text-xs" disabled={!picked.size || busy}
              onClick={() => run(async () => `${(await api.trashAssets([...picked])).removed} moved to the trash`)}>
              <Trash2 size={13} /> Move to trash{picked.size ? ` (${picked.size}, ${humanBytes(pickedBytes)})` : ""}
            </button>
          </div>
        ) : undefined}>
        {!data ? <Spinner size={20} />
          : !data.scan.finished ? <Empty label="The projects are not checked yet. Nothing is listed until they are." />
          : !assets.length ? <Empty label="Everything is in use." />
          : (
            <div className="grid grid-cols-3 md:grid-cols-5 xl:grid-cols-7 gap-2">
              {assets.map((a) => <Pick key={a.id} asset={a} on={picked.has(a.id)} onToggle={() => toggle(a.id)} />)}
            </div>
          )}
      </Section>

      {jobs.length > 0 && (
        <Section title={`Failed jobs (${jobs.length})`} desc="Failed or canceled, with no file on disk."
          right={<button className="btn text-xs" disabled={busy}
            onClick={() => run(async () => `${(await api.clearFailedJobs()).removed} jobs removed`)}><Trash2 size={13} /> Remove from the list</button>}>
          <ul className="text-sm divide-y divide-line max-h-72 overflow-y-auto">
            {jobs.map((j) => (
              <li key={j.id} className="py-1.5 flex gap-3">
                <span className="w-64 truncate shrink-0" title={j.label}>{j.label || j.stage}</span>
                <span className="text-muted truncate flex-1" title={j.error}>{j.error}</span>
                <span className="text-muted shrink-0">{timeAgo(j.created_at)}</span>
              </li>
            ))}
          </ul>
        </Section>
      )}

      {items.length > 0 && (
        <Section title={`Trash (${items.length}, ${humanBytes(trash?.bytes)})`} desc="Still on disk, in data/trash."
          right={
            <div className="flex gap-2">
              <button className="btn text-xs" disabled={busy}
                onClick={() => run(async () => `${(await api.restoreAssets(items.map((t) => t.id))).restored} restored`)}><Undo2 size={13} /> Restore all</button>
              <button className="btn text-xs text-danger" disabled={busy}
                onClick={() => window.confirm(`Delete ${items.length} files for good? This cannot be undone.`)
                  && run(async () => `${humanBytes((await api.emptyTrash()).freed)} freed`)}><Trash2 size={13} /> Delete for good</button>
            </div>
          }>
          <ul className="text-sm divide-y divide-line max-h-96 overflow-y-auto">
            {items.map((t) => (
              <li key={t.id} className="py-1.5 flex items-center gap-3">
                {t.preview ? <img src={`/api/file?path=${encodeURIComponent(t.preview)}`} alt="" loading="lazy" className="w-10 h-10 object-contain bg-panel2 rounded" />
                  : <span className="w-10 h-10 flex items-center justify-center bg-panel2 rounded text-muted"><Box size={16} /></span>}
                <span className="truncate flex-1">{t.name}</span>
                <span className="text-muted">{t.target_game}</span>
                <span className="text-muted tabular-nums">{humanBytes(t.size_bytes)}</span>
                <button className="btn-ghost text-xs" disabled={busy}
                  onClick={() => run(async () => { await api.restoreAssets([t.id]); return `${t.name} restored`; })}><Undo2 size={13} /> Restore</button>
              </li>
            ))}
          </ul>
        </Section>
      )}
    </div>
  );
}

function Pick({ asset, on, onToggle }: { asset: Asset; on: boolean; onToggle: () => void }) {
  return (
    <label className={cls("card overflow-hidden cursor-pointer relative", on && "ring-2 ring-brand border-brand")} title={asset.prompt || asset.name}>
      <input type="checkbox" className="absolute top-2 left-2 h-4 w-4 accent-brand-600 z-10" checked={on} onChange={onToggle} />
      <div className="aspect-square bg-panel2">
        {asset.type === "video" ? <video src={`${assetFileUrl(asset.id)}#t=0.1`} preload="metadata" muted className="w-full h-full object-contain" />
          : asset.preview_path || asset.type !== "model" ? <img src={`/api/assets/${asset.id}/preview`} alt="" loading="lazy" className="w-full h-full object-contain" />
          : <div className="w-full h-full flex items-center justify-center text-muted"><Box size={24} /></div>}
      </div>
      <div className="p-1.5 text-xs">
        <div className="truncate">{asset.name}</div>
        <div className="text-muted truncate">{[asset.target_game, humanBytes(asset.size_bytes)].filter(Boolean).join(" · ")}</div>
      </div>
    </label>
  );
}
