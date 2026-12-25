// THE PICTURE OF A MODEL NOBODY PHOTOGRAPHED.
//
// A model found in a game's folder comes with no preview. The first time its card is on screen, one
// hidden <model-viewer> opens the file, takes the picture and gives it to the backend, which keeps
// it: each model is drawn once, ever. One at a time, because a hundred open WebGL contexts is a
// crashed tab. A .blend opens in no browser, so Blender draws that one.
import { api, assetFileUrl } from "../api/client";
import type { Asset } from "../types";

type Viewer = HTMLElement & { src: string | null; toBlob(o?: object): Promise<Blob>; updateComplete: Promise<unknown> };

const WEB = /\.(glb|gltf|vrm)$/i;
const TIMEOUT = 45_000;
const waiting: { asset: Asset; done: (a: Asset | null) => void }[] = [];
const tried = new Set<string>();       // one attempt per session: a file that fails would fail again
let busy = false;
let viewer: Viewer | null = null;

function theViewer(): Viewer {
  if (viewer?.isConnected) return viewer;
  viewer = document.createElement("model-viewer") as Viewer;
  for (const [k, v] of Object.entries({ loading: "eager", reveal: "auto", "shadow-intensity": "0", exposure: "1.1",
    "interaction-prompt": "none", "camera-orbit": "25deg 78deg 105%" })) viewer.setAttribute(k, v);
  // On screen but invisible: <model-viewer> does not draw what is outside the window.
  viewer.style.cssText = "position:fixed;left:0;bottom:0;width:384px;height:384px;opacity:0;pointer-events:none;z-index:-1";
  document.body.appendChild(viewer);
  return viewer;
}

async function draw(asset: Asset): Promise<Asset> {
  if (/\.blend$/i.test(asset.path)) return api.blendPreview(asset.id);
  const v = theViewer();
  await new Promise<void>((resolve, reject) => {
    const end = (fn: () => void) => () => {
      clearTimeout(timer);
      v.removeEventListener("load", ok);
      v.removeEventListener("error", bad);
      fn();
    };
    const ok = end(resolve);
    const bad = end(() => reject(new Error("the file did not open")));
    const timer = setTimeout(bad, TIMEOUT);
    v.addEventListener("load", ok);
    v.addEventListener("error", bad);
    v.src = assetFileUrl(asset.id);
  });
  await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
  const picture = await v.toBlob({ mimeType: "image/png", idealAspect: false });
  return api.putPreview(asset.id, picture);
}

async function pump() {
  if (busy) return;
  busy = true;
  for (let next = waiting.shift(); next; next = waiting.shift()) {
    const { asset, done } = next;
    done(await draw(asset).catch((e: Error) => {
      // Refused only because a job needs the memory: the next time the card is seen it may ask again.
      if (!/low memory/.test(e.message)) tried.add(asset.id);
      return null;
    }));
  }
  busy = false;
  viewer?.remove();                    // gives the last model's memory back
  viewer = null;
}

export const canDraw = (a: Asset) => a.type === "model" && !a.preview_path && (WEB.test(a.path) || /\.blend$/i.test(a.path));

/** Ask for a picture. Returns a cancel, for a card that scrolled away before its turn. */
export function requestThumb(asset: Asset, done: (a: Asset | null) => void): () => void {
  if (tried.has(asset.id)) { done(null); return () => {}; }
  const item = { asset, done };
  waiting.push(item);
  void pump();
  return () => {
    const i = waiting.indexOf(item);
    if (i >= 0) waiting.splice(i, 1);
  };
}
