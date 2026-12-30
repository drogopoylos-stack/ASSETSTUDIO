import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { create } from "zustand";

/** One picture at full size. The chat rows only ASK for it; the window itself is drawn once, by
 *  <ImageViewHost/> at the top of the app. It used to live inside the row that was clicked, and
 *  the chat rebuilds its rows while an agent writes (a step folds away, the streamed answer is
 *  replaced by the saved one) - so the picture you were looking at closed by itself. */
export interface OpenImage {
  src: string; current?: string; info?: string; name: string;
  onOpen: () => void; onReveal: () => void;
}
const useImageView = create<{ image: OpenImage | null }>(() => ({ image: null }));
export const viewImage = (image: OpenImage) => useImageView.setState({ image });
const close = () => useImageView.setState({ image: null });

export function ImageViewHost() {
  const image = useImageView((s) => s.image);
  return image ? <ImageView key={image.src} {...image} /> : null;
}

/** A picture at full size inside the Studio: it opens at once, where the Windows viewer can take
 *  seconds to start. Click the picture for 1:1, Esc or a click outside to close. */
function ImageView({ src: asked, current, info, name, onOpen, onReveal }: OpenImage) {
  const [full, setFull] = useState(false);
  const [older, setOlder] = useState(false);     // the file was written again after this message
  const [newest, setNewest] = useState(false);
  const src = newest && current ? current : asked;
  useEffect(() => {
    let live = true;
    if (info) fetch(info).then((r) => r.json()).then((r) => { if (live) setOlder(!!r.older); }).catch(() => {});
    return () => { live = false; };
  }, [info]);
  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") close(); };
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, []);
  return createPortal(
    <div className="fixed inset-0 z-[1300] bg-black/85 flex flex-col" data-image-view onClick={close}>
      <div className="flex items-center gap-2 px-4 py-2 text-xs text-white/80" onClick={(e) => e.stopPropagation()}>
        <span className="font-mono truncate flex-1" title={name}>{name}</span>
        {older && <>
          <span className="text-warn">{newest ? "The newest file" : "The picture from the time of this message"}</span>
          <button className="px-2 py-1 rounded bg-white/10 hover:bg-white/20" onClick={() => setNewest((v) => !v)}>
            {newest ? "Show the one from the message" : "Show the newest"}</button>
        </>}
        <button className="px-2 py-1 rounded bg-white/10 hover:bg-white/20" onClick={() => { close(); onOpen(); }}>Open in Windows</button>
        <button className="px-2 py-1 rounded bg-white/10 hover:bg-white/20" onClick={() => { close(); onReveal(); }}>Show in folder</button>
        <button className="px-2 py-1 rounded bg-white/10 hover:bg-white/20" onClick={close}>Close (Esc)</button>
      </div>
      <div className={full ? "flex-1 overflow-auto" : "flex-1 flex items-center justify-center p-4 min-h-0"}>
        <img src={src} alt={name} onClick={(e) => { e.stopPropagation(); setFull((v) => !v); }}
          className={full ? "max-w-none cursor-zoom-out" : "max-w-full max-h-full object-contain cursor-zoom-in"} />
      </div>
    </div>,
    document.body,
  );
}
