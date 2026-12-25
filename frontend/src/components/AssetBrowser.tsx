import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import {
  Box, Brush, ChevronDown, ChevronRight, Download, Film, FolderOpen, Gamepad2, Image as ImageIcon, Library, RotateCw,
  Save, Search, ShieldAlert, ThumbsDown, ThumbsUp, Trash2, X,
} from "lucide-react";
import { api, assetFileUrl } from "../api/client";
import { useStore } from "../store/useStore";
import type { Asset, CatalogScan, GameCount } from "../types";
import ModelViewer from "./ModelViewer";
import { canDraw, requestThumb } from "./modelThumbs";
import { cls, Empty, fmtCost, humanBytes, Spinner, timeAgo } from "./ui";

export type BrowserKind = "models" | "media";
type Commercial = "yes" | "no" | "unknown";
interface Shelf { id: string; label: string; count: number }
interface EditState { name: string; category: string; tags: string; target_game: string; license: string; commercial: Commercial }

const PAGE = 48;
const PER_GAME = 10;           // "All games" shows the newest few of each
const ALL = "*";               // every game, a section each
const NONE = "-";              // what the API calls "belongs to no game"
const NO_GAME = "No game";

const gameKey = (g: GameCount) => g.id || NONE;
const previewUrl = (a: Asset) => `/api/assets/${a.id}/preview?v=${encodeURIComponent(a.preview_path || "")}`;

// What each view counts, from the same row the games list shows.
const PLACES: { id: string; label: string; title: string; count: (g: GameCount) => number }[] = [
  { id: "ready", label: "Models", title: "Everything but the work files", count: (g) => g.total - g.work },
  { id: "game", label: "In the game", title: "The file sits where the game loads it from", count: (g) => g.game },
  { id: "studio", label: "Made in the Studio", title: "Made by a Studio job, or imported", count: (g) => g.studio },
  { id: "work", label: "Work files", title: "Sources, tests and older versions in the game's folders, its worktrees and scratch", count: (g) => g.work },
];
const MEDIA_TYPES: { id: string; label: string; count: (g: GameCount) => number }[] = [
  { id: "", label: "All", count: (g) => g.total },
  { id: "image", label: "Pictures", count: (g) => g.total - g.videos },
  { id: "video", label: "Videos", count: (g) => g.videos },
];

function editFrom(a: Asset): EditState {
  return {
    name: a.name, category: a.category || "", tags: (a.tags || []).join(", "), target_game: a.target_game || "",
    license: a.license || "", commercial: a.commercial_ok === true ? "yes" : a.commercial_ok === false ? "no" : "unknown",
  };
}
const tagList = (s: string) => s.split(",").map((t) => t.trim()).filter(Boolean);

export default function AssetBrowser({ kind, onCleanup }: { kind: BrowserKind; onCleanup?: () => void }) {
  const toast = useStore((s) => s.toast);
  const recentLen = useStore((s) => s.recentAssets.length);
  const models = kind === "models";

  const [games, setGames] = useState<GameCount[]>([]);
  const [scan, setScan] = useState<CatalogScan | null>(null);
  const [game, setGame] = useState(ALL);
  const [place, setPlace] = useState("ready");
  const [type, setType] = useState("");
  const [category, setCategory] = useState("");
  const [shelves, setShelves] = useState<Shelf[]>([]);
  const [searchInput, setSearchInput] = useState("");
  const [search, setSearch] = useState("");

  // One list per section: every game in "All games", else the one that is open.
  const [lists, setLists] = useState<Record<string, Asset[]>>({});
  const [more, setMore] = useState(false);
  const [loading, setLoading] = useState(true);
  const [selected, setSelected] = useState<Asset | null>(null);

  useEffect(() => {
    const t = setTimeout(() => setSearch(searchInput.trim()), 300);
    return () => clearTimeout(t);
  }, [searchInput]);

  const countOf = useCallback((g: GameCount) => models
    ? PLACES.find((p) => p.id === place)!.count(g)
    : MEDIA_TYPES.find((t) => t.id === type)!.count(g), [models, place, type]);

  const loadGames = useCallback(async () => {
    const r = await api.catalogGames(kind);
    setGames(r.games);
    setScan(r.scan);
    return r;
  }, [kind]);

  // A search looks in every game at once, in one flat list.
  const flat = game !== ALL || !!search;
  const query = useCallback((g: string) => ({
    kind, place: models ? place : "", type, category, search, target_game: g === ALL ? "" : g,
  }), [kind, models, place, type, category, search]);

  const ticket = useRef(0);
  const load = useCallback(async (keep = PAGE) => {
    const mine = ++ticket.current;
    setLoading(true);
    try {
      const { games: gs } = await loadGames();
      let next: Record<string, Asset[]>;
      if (flat) {
        const rows = await api.assets({ ...query(game), limit: Math.max(PAGE, keep) });
        next = { [game]: rows };
        if (mine === ticket.current) setMore(rows.length >= Math.max(PAGE, keep));
      } else {
        const keys = gs.filter((g) => countOf(g) > 0).map(gameKey);
        const rows = await Promise.all(keys.map((k) => api.assets({ ...query(k), limit: PER_GAME })));
        next = Object.fromEntries(keys.map((k, i) => [k, rows[i]]));
        if (mine === ticket.current) setMore(false);
      }
      if (mine === ticket.current) setLists(next);      // an answer to an older question is dropped
    } catch (e: any) {
      toast(`Failed to load the ${kind === "models" ? "catalog" : "media"}: ${e.message}`, "danger");
    } finally {
      if (mine === ticket.current) setLoading(false);
    }
  }, [loadGames, flat, query, game, countOf, kind, toast]);

  useEffect(() => { void load(); }, [load]);

  // A new asset arrived: refresh what is on screen, keeping its length.
  const shown = useRef(0);
  shown.current = flat ? (lists[game]?.length ?? 0) : 0;
  const reload = useRef(load);
  reload.current = load;
  useEffect(() => { if (recentLen) void reload.current(shown.current); }, [recentLen]);

  useEffect(() => {
    if (!models) return;
    api.catalogCategories({ kind, place, target_game: game === ALL ? "" : game })
      .then((r) => setShelves(r.categories.filter((s) => s.count > 0))).catch(() => {});
  }, [models, kind, place, game, games]);

  // Look through the games' folders when the last look is old, and show what it found.
  useEffect(() => {
    if (models) api.catalogScan(900).then((r) => setScan(r.scan)).catch(() => {});
  }, [models]);
  const scanning = !!scan?.running;
  useEffect(() => {
    if (!scanning) return;
    const t = setInterval(async () => {
      const r = await api.catalogGames(kind).catch(() => null);
      if (r && !r.scan.running) { setScan(r.scan); void reload.current(shown.current); }
    }, 2500);
    return () => clearInterval(t);
  }, [scanning, kind]);

  async function rescan() {
    const r = await api.catalogScan(0).catch((e) => { toast(e.message, "danger"); return null; });
    if (r) setScan(r.scan);
  }

  async function loadMore() {
    const have = lists[game] ?? [];
    const rows = await api.assets({ ...query(game), limit: PAGE, offset: have.length }).catch(() => []);
    setLists({ [game]: [...have, ...rows.filter((r) => !have.some((h) => h.id === r.id))] });
    setMore(rows.length === PAGE);
  }

  function openGame(id: string) {
    setGame(id);
    setCategory("");
  }

  const patchRow = useCallback((a: Asset) => {
    setLists((ls) => Object.fromEntries(Object.entries(ls).map(([k, rows]) => [k, rows.map((r) => (r.id === a.id ? a : r))])));
    setSelected((s) => (s?.id === a.id ? a : s));
  }, []);

  async function remove(a: Asset) {
    const ask = a.place
      ? `Take "${a.name}" off the Catalog? Its file stays in the game's folder.`
      : `Move "${a.name}" to the trash? You can restore it from Clean-up.`;
    if (!window.confirm(ask)) return;
    try {
      await api.trashAssets([a.id]);
      setSelected(null);
      toast(a.place ? "Taken off the Catalog" : "Moved to the trash", "ok");
      void load(shown.current);
    } catch (e: any) {
      toast(`Could not remove it: ${e.message}`, "danger");
    }
  }

  const reveal = (body: { asset_id?: string; category?: string }) =>
    api.revealLibrary(body).catch((e: any) => toast(`Could not open the folder: ${e.message}`, "danger"));

  const all = models ? "All games" : "All projects";
  const label = (id: string) => (id === ALL ? all : id === NONE ? NO_GAME : id);
  const total = useMemo(() => games.reduce((n, g) => n + countOf(g), 0), [games, countOf]);
  const current = game === ALL ? games : games.filter((g) => gameKey(g) === game);
  const rows = lists[game] ?? [];
  const nothing = flat ? rows.length === 0 : Object.values(lists).every((r) => r.length === 0);
  const card = (a: Asset) => (
    <Card key={a.id} asset={a} selected={a.id === selected?.id} onOpen={setSelected} onDrawn={patchRow} />
  );

  return (
    <div className="flex gap-4 items-start">
      <nav className="w-52 shrink-0 sticky top-4 card p-2 max-h-[calc(100vh-7rem)] overflow-y-auto" aria-label={all}>
        <GameRow label={all} count={total} active={game === ALL} onClick={() => openGame(ALL)} />
        <div className="border-t border-line my-1.5" />
        {games.filter((g) => countOf(g) > 0 || gameKey(g) === game).map((g) => (
          <GameRow key={gameKey(g)} label={g.id || NO_GAME} count={countOf(g)} active={game === gameKey(g)}
            onClick={() => openGame(gameKey(g))} />
        ))}
      </nav>

      <div className="flex-1 min-w-0 space-y-4">
        <div className="flex items-center gap-2 flex-wrap">
          <h2 className="text-lg font-semibold flex items-center gap-2 mr-auto">
            {models ? <Library size={18} className="text-brand" /> : <ImageIcon size={18} className="text-brand" />}
            {models ? "Catalog" : "Media"}
            <span className="text-muted font-normal">{label(game)}</span>
          </h2>
          <div className="relative w-64">
            <Search size={14} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-muted pointer-events-none" />
            <input className="input pl-8" value={searchInput} onChange={(e) => setSearchInput(e.target.value)}
              placeholder="Name, tag or prompt" aria-label="Search" />
          </div>
          {models && (
            <button className="btn-ghost" onClick={rescan} disabled={scanning}
              title={scan?.error || (scan?.finished ? `Folders last read ${timeAgo(scan.finished)}` : "Look through the games' folders for models")}>
              {scanning ? <Spinner size={15} /> : <RotateCw size={15} />} {scanning ? "Looking for models…" : "Find new models"}
            </button>
          )}
          {models && (
            <button className="btn-ghost" onClick={() => reveal({ category })} title="The folder with the models the Studio made">
              <FolderOpen size={15} /> Open folder
            </button>
          )}
          {onCleanup && <button className="btn-ghost" onClick={onCleanup}><Brush size={15} /> Clean-up</button>}
        </div>

        <div className="flex items-center gap-1.5 flex-wrap">
          {(models ? PLACES : MEDIA_TYPES).map((p) => (
            <Chip key={p.id} active={(models ? place : type) === p.id} title={"title" in p ? String(p.title) : undefined}
              count={current.reduce((n, g) => n + p.count(g), 0)}
              onClick={() => { if (models) { setPlace(p.id); setCategory(""); } else setType(p.id); }}>
              {p.label}
            </Chip>
          ))}
        </div>
        {models && shelves.length > 1 && (
          <div className="flex items-center gap-1.5 flex-wrap">
            {shelves.map((s) => (
              <Chip key={s.id} active={category === s.id} count={s.count}
                onClick={() => setCategory(category === s.id ? "" : s.id)}>{s.label}</Chip>
            ))}
          </div>
        )}

        {loading && nothing ? (
          <div className="flex justify-center py-16"><Spinner size={26} /></div>
        ) : nothing ? (
          <Empty icon={<FolderOpen size={26} />} label={search ? `Nothing matches "${search}".` : "Nothing here yet."} />
        ) : flat ? (
          <>
            <Grid>{rows.map(card)}</Grid>
            {more && (
              <div className="flex justify-center"><button className="btn" onClick={loadMore}><ChevronDown size={15} /> Load more</button></div>
            )}
          </>
        ) : (
          games.map((g) => {
            const k = gameKey(g);
            const list = lists[k] ?? [];
            if (!list.length) return null;
            const count = category ? null : countOf(g);
            return (
              <section key={k} className="space-y-2">
                <button className="flex items-center gap-2 group" onClick={() => setGame(k)}>
                  <h3 className="font-semibold">{g.id || NO_GAME}</h3>
                  {count != null && <span className="text-sm text-muted tabular-nums">{count}</span>}
                  {(count == null ? list.length === PER_GAME : count > list.length) && (
                    <span className="text-sm text-brand inline-flex items-center group-hover:underline">Show all <ChevronRight size={14} /></span>
                  )}
                </button>
                <Grid>{list.map(card)}</Grid>
              </section>
            );
          })
        )}
      </div>

      {selected && (
        <Drawer key={selected.id} asset={selected} games={games} shelves={shelves} onClose={() => setSelected(null)}
          onSaved={(a) => { patchRow(a); void loadGames(); }} onRemove={remove} onReveal={() => reveal({ asset_id: selected.id })} />
      )}
    </div>
  );
}

function Grid({ children }: { children: ReactNode }) {
  return <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5 gap-3">{children}</div>;
}

function GameRow({ label, count, active, onClick }: { label: string; count: number; active: boolean; onClick: () => void }) {
  return (
    <button onClick={onClick} title={label} aria-current={active || undefined}
      className={cls("w-full flex items-center gap-2 px-2 py-1.5 rounded text-sm text-left hover:bg-panel2",
        active ? "bg-panel2 text-text font-medium" : "text-muted")}>
      <span className="truncate flex-1">{label}</span>
      <span className="text-xs tabular-nums">{count}</span>
    </button>
  );
}

function Chip({ active, count, title, onClick, children }: {
  active: boolean; count: number; title?: string; onClick: () => void; children: ReactNode;
}) {
  return (
    <button onClick={onClick} title={title} aria-pressed={active}
      className={cls("chip cursor-pointer", active ? "bg-brand/20 text-brand border-brand" : "hover:border-brand")}>
      {children} <span className="text-muted tabular-nums">{count}</span>
    </button>
  );
}

function Card({ asset, selected, onOpen, onDrawn }: {
  asset: Asset; selected: boolean; onOpen: (a: Asset) => void; onDrawn: (a: Asset) => void;
}) {
  const polys = asset.meta?.polys;
  return (
    <button onClick={() => onOpen(asset)} title={asset.name}
      className={cls("card overflow-hidden text-left transition-colors hover:border-brand", selected && "ring-2 ring-brand border-brand")}>
      <div className="aspect-square bg-panel2 relative">
        <Thumb asset={asset} onDrawn={onDrawn} />
        <span className="absolute top-2 left-2 flex gap-1">
          {(asset.place === "game" || asset.meta?.in_game) && <Badge><Gamepad2 size={11} /> in game</Badge>}
          {asset.type === "video" && <Badge><Film size={11} /> {asset.meta?.duration ? `${Math.round(asset.meta.duration)} s` : "video"}</Badge>}
        </span>
        <span className="absolute top-2 right-2 flex gap-1">
          {asset.tags.includes("good-ref") && <Badge tone="text-ok"><ThumbsUp size={11} /></Badge>}
          {asset.tags.includes("bad-ref") && <Badge tone="text-warn"><ThumbsDown size={11} /></Badge>}
          {asset.commercial_ok === false && <Badge tone="text-danger">non-commercial</Badge>}
        </span>
      </div>
      <div className="p-2.5">
        <div className="text-sm font-medium truncate">{asset.name}</div>
        <div className="mt-1 flex items-center gap-2 text-[11px] text-muted">
          <span>{humanBytes(asset.size_bytes)}</span>
          {polys ? <span>{Number(polys).toLocaleString()} tris</span>
            : asset.meta?.width ? <span>{asset.meta.width}×{asset.meta.height}</span> : null}
          <span className="ml-auto">{timeAgo(asset.created_at)}</span>
        </div>
      </div>
    </button>
  );
}

function Badge({ tone, children }: { tone?: string; children: ReactNode }) {
  return <span className={cls("chip bg-black/60 text-white inline-flex items-center gap-1", tone)}>{children}</span>;
}

/** The picture of an asset; a model without one is drawn the first time its card is on screen. */
function Thumb({ asset, onDrawn }: { asset: Asset; onDrawn: (a: Asset) => void }) {
  const box = useRef<HTMLDivElement>(null);
  const [drawing, setDrawing] = useState(false);
  const wants = canDraw(asset);
  useEffect(() => {
    if (!wants || !box.current) return;
    let cancel = () => {};
    const io = new IntersectionObserver((es) => {
      cancel();
      cancel = () => {};
      if (!es[es.length - 1].isIntersecting) return setDrawing(false);
      setDrawing(true);
      cancel = requestThumb(asset, (a) => { setDrawing(false); if (a) onDrawn(a); });
    });
    io.observe(box.current);
    return () => { io.disconnect(); cancel(); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [wants, asset.id]);

  if (asset.type === "video") {
    return <video src={`${assetFileUrl(asset.id)}#t=0.1`} preload="metadata" muted className="w-full h-full object-contain" />;
  }
  if (asset.type === "model" && !asset.preview_path) {
    return (
      <div ref={box} className="w-full h-full flex flex-col items-center justify-center gap-1 text-muted">
        {drawing ? <Spinner size={20} /> : <Box size={28} />}
        <span className="text-[11px]">{asset.path.split(".").pop()}</span>
      </div>
    );
  }
  return <img src={previewUrl(asset)} loading="lazy" alt="" className="w-full h-full object-contain" />;
}

function Drawer({ asset, games, shelves, onClose, onSaved, onRemove, onReveal }: {
  asset: Asset; games: GameCount[]; shelves: Shelf[]; onClose: () => void;
  onSaved: (a: Asset) => void; onRemove: (a: Asset) => void; onReveal: () => void;
}) {
  const toast = useStore((s) => s.toast);
  const [edit, setEdit] = useState(() => editFrom(asset));
  const [saving, setSaving] = useState(false);
  const [allShelves, setAllShelves] = useState<Shelf[]>(shelves);
  const base = editFrom(asset);
  const dirty = (Object.keys(base) as (keyof EditState)[]).some((k) => base[k] !== edit[k]);
  const isModel = asset.type === "model";
  const usedIn: string[] = asset.meta?.used_in ?? [];

  useEffect(() => { api.catalogCategories().then((r) => setAllShelves(r.categories)).catch(() => {}); }, []);
  useEffect(() => {
    const key = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [onClose]);

  async function save(patch: Partial<Asset>, done: string) {
    setSaving(true);
    try {
      const a = await api.patchAsset(asset.id, patch);
      setEdit(editFrom(a));
      onSaved(a);
      toast(done, "ok");
    } catch (e: any) {
      toast(`Save failed: ${e.message}`, "danger");
    } finally {
      setSaving(false);
    }
  }
  const saveEdit = () => save({
    name: edit.name.trim() || asset.name, category: edit.category, tags: tagList(edit.tags),
    target_game: edit.target_game.trim(), license: edit.license.trim(),
    commercial_ok: edit.commercial === "yes" ? true : edit.commercial === "no" ? false : null,
  }, "Saved");

  // A reference is a tag, so an agent can find it, and Clean-up never offers it.
  const mark = (tag: "good-ref" | "bad-ref") => {
    const has = asset.tags.includes(tag);
    const rest = asset.tags.filter((t) => t !== "good-ref" && t !== "bad-ref");
    void save({ tags: has ? rest : [...rest, tag] }, has ? "Mark removed" : tag === "good-ref" ? "Kept as a good reference" : "Kept as a bad reference");
  };

  const text = (k: "name" | "tags" | "license", l: string, placeholder = "") => (
    <label className="block"><span className="label">{l}</span>
      <input className="input" value={edit[k]} placeholder={placeholder} onChange={(e) => setEdit({ ...edit, [k]: e.target.value })} />
    </label>
  );

  return (
    <>
      <div className="fixed inset-0 bg-black/50 z-40" onClick={onClose} aria-hidden />
      <aside className="fixed top-0 right-0 h-full w-full max-w-md bg-panel border-l border-line z-50 flex flex-col shadow-card">
        <div className="flex items-center justify-between px-4 py-3 border-b border-line">
          <div className="min-w-0">
            <h3 className="font-semibold truncate" title={asset.name}>{asset.name}</h3>
            <div className="text-xs text-muted">{asset.target_game || NO_GAME} · {timeAgo(asset.created_at)}</div>
          </div>
          <button className="btn-ghost !px-2 !py-2" onClick={onClose} title="Close"><X size={18} /></button>
        </div>

        <div className="flex-1 overflow-y-auto p-4 space-y-4">
          <div className="card overflow-hidden aspect-square bg-panel2">
            {asset.type === "video" ? <video src={assetFileUrl(asset.id)} controls className="w-full h-full object-contain" />
              : isModel && /\.(glb|gltf|vrm)$/i.test(asset.path) ? <ModelViewer assetId={asset.id} />
              : isModel && !asset.preview_path ? (
                <div className="w-full h-full flex items-center justify-center text-muted"><Box size={40} /></div>
              ) : <img src={isModel ? previewUrl(asset) : assetFileUrl(asset.id)} alt="" className="w-full h-full object-contain" />}
          </div>

          <div className="flex gap-2">
            <button className={cls("btn flex-1 justify-center", asset.tags.includes("good-ref") && "border-ok text-ok")}
              disabled={saving} onClick={() => mark("good-ref")}><ThumbsUp size={15} /> Good reference</button>
            <button className={cls("btn flex-1 justify-center", asset.tags.includes("bad-ref") && "border-warn text-warn")}
              disabled={saving} onClick={() => mark("bad-ref")}><ThumbsDown size={15} /> Bad reference</button>
          </div>

          {asset.commercial_ok === false && (
            <div className="card p-3 flex items-start gap-2 border-danger/40 text-sm text-danger">
              <ShieldAlert size={15} className="shrink-0 mt-0.5" /> Not for commercial use. Do not ship it in a paid game.
            </div>
          )}

          <div className="grid grid-cols-2 gap-x-3 gap-y-2 text-sm">
            <Meta label="Made with" value={asset.provider_id || asset.meta?.generator || "unknown"} />
            <Meta label="Size" value={humanBytes(asset.size_bytes)} />
            {isModel ? <Meta label="Triangles" value={asset.meta?.polys ? Number(asset.meta.polys).toLocaleString() : "unknown"} />
              : <Meta label="Dimensions" value={asset.meta?.width ? `${asset.meta.width}×${asset.meta.height}` : "unknown"} />}
            {asset.cost > 0 && <Meta label="Cost" value={fmtCost(asset.cost)} />}
            {asset.seed != null && <Meta label="Seed" value={String(asset.seed)} />}
            {!!asset.meta?.copies && <Meta label="Same file elsewhere" value={`${asset.meta.copies} copies`} />}
          </div>

          <Paths label="File" paths={[asset.path]} />
          {asset.meta?.source_blend && <Paths label="Blender source" paths={[asset.meta.source_blend]} />}
          {usedIn.length > 0 && <Paths label="Used in" paths={usedIn} />}
          {asset.prompt && (
            <div><span className="label">Prompt</span>
              <p className="text-sm whitespace-pre-wrap break-words bg-panel2 border border-line rounded-lg px-3 py-2 max-h-32 overflow-y-auto">{asset.prompt}</p>
            </div>
          )}

          <div className="border-t border-line pt-4 space-y-3">
            {text("name", "Name")}
            <label className="block"><span className="label">Game</span>
              <input className="input" list="catalog-games" value={edit.target_game}
                onChange={(e) => setEdit({ ...edit, target_game: e.target.value })} />
              <datalist id="catalog-games">{games.filter((g) => g.id).map((g) => <option key={g.id} value={g.id} />)}</datalist>
            </label>
            <label className="block"><span className="label">Category</span>
              <select className="input" value={edit.category} onChange={(e) => setEdit({ ...edit, category: e.target.value })}>
                <option value="">Unsorted</option>
                {allShelves.filter((s) => s.id !== "unsorted").map((s) => <option key={s.id} value={s.id}>{s.label}</option>)}
              </select>
            </label>
            {text("tags", "Tags", "enemy, boss, blue")}
            {text("license", "License", "CC0, own work…")}
            <label className="block"><span className="label">Commercial use</span>
              <select className="input" value={edit.commercial} onChange={(e) => setEdit({ ...edit, commercial: e.target.value as Commercial })}>
                <option value="yes">Yes</option>
                <option value="no">No</option>
                <option value="unknown">Unknown</option>
              </select>
            </label>
          </div>
        </div>

        <div className="border-t border-line p-3 flex gap-2">
          <button className="btn-primary flex-1 justify-center" disabled={saving || !dirty} onClick={saveEdit}>
            {saving ? <Spinner size={15} /> : <Save size={15} />} Save changes
          </button>
          <a className="btn" href={assetFileUrl(asset.id)} download title="Download the file"><Download size={15} /></a>
          <button className="btn" onClick={onReveal} title="Show the file in Explorer"><FolderOpen size={15} /></button>
          <button className="btn text-danger" onClick={() => onRemove(asset)}
            title={asset.place ? "Take it off the Catalog (the file stays)" : "Move it to the trash"}><Trash2 size={15} /></button>
        </div>
      </aside>
    </>
  );
}

function Meta({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <div className="text-xs text-muted">{label}</div>
      <div className="truncate" title={value}>{value}</div>
    </div>
  );
}

function Paths({ label, paths }: { label: string; paths: string[] }) {
  return (
    <div>
      <span className="label">{label}</span>
      <div className="text-xs font-mono text-muted break-all bg-panel2 border border-line rounded-lg px-3 py-2 space-y-1">
        {paths.map((p) => <p key={p}>{p}</p>)}
      </div>
    </div>
  );
}
