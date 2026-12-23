import type { GameAsset } from "../api/client";

export type Capture = {
  version: string;
  time: number;
  blob: Blob;
  note: string;
};
function database() {
  return new Promise<IDBDatabase>((resolve, reject) => {
    const req = indexedDB.open("studio-review", 1);
    req.onupgradeneeded = () => req.result.createObjectStore("versions");
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

// Keep only explicit snapshots. Never copy a whole project during a scan.
export async function snapshots(path: string, add?: Capture, remove?: string) {
  const db = await database();
  try {
    return await new Promise<Capture[]>((resolve, reject) => {
      const tx = db.transaction(
        "versions",
        add || remove ? "readwrite" : "readonly",
      );
      const store = tx.objectStore("versions");
      const req = store.get(path);
      let rows: Capture[] = [];
      req.onsuccess = () => {
        rows = (req.result || []).filter(
          (r: Capture) => r.version !== (add?.version || remove),
        );
        if (add) rows.unshift(add);
        if (add || remove) store.put(rows, path);
      };
      tx.oncomplete = () => resolve(rows);
      tx.onabort = () => reject(tx.error);
    });
  } finally {
    db.close();
  }
}

export async function capture(asset: GameAsset, url: string, note: string) {
  const res = await fetch(url);
  if (!res.ok) throw Error("Could not save preview");
  const blob = await res.blob();
  if (!blob.size) throw Error("Empty preview");
  return snapshots(asset.path, {
    version: asset.version,
    time: asset.modified,
    blob,
    note,
  });
}
