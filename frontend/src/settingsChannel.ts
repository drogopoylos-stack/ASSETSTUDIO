/** The channel on which a saved setting reaches every window of the Studio, this one included. */
export const SETTINGS_CHANNEL = "studio-settings";

/** Tell every window of the Studio that settings changed. The client calls this after a save. */
export function announceSettings(patch: any) {
  try {
    if (typeof BroadcastChannel === "undefined") return;
    const ch = new BroadcastChannel(SETTINGS_CHANNEL);
    ch.postMessage({ patch: patch || {} });
    ch.close();
  } catch { /* nothing listens; nothing lost */ }
}
