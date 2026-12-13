import { useEffect, useState } from "react";
import { Cpu, Sparkles } from "lucide-react";
import { api } from "../api/client";
import { cls, pollWhileVisible } from "./ui";
import { feedAgent, PREFS_EVENT, readEffort, readPref } from "./sendPrefs";
import { friendlyModel } from "./modelLabel";

const EFFORT_LABEL: Record<string, string> = {
  low: "low", medium: "medium", high: "high", xhigh: "x-high", max: "max",
  ultracode: "ultracode · x-high",
  // Codex's own levels
  ultra: "ultra", minimal: "minimal", none: "none",
};

// Shows the model (and the selected effort/ultracode) for a Claude Code session —
// e.g. "Opus 4.8 · ultracode". Pass `model` (mission card: what actually ran) or `projectId`
// (Workspace header: self-polls). The HEADER names the model the chat box is set to — the one the
// next message uses — and changes the moment you pick another; it used to name the model of the
// last answer and catch up only after a send. A mission card still names what ran.
export function ModelBadge({ model: modelProp, projectId, folderId, className, cli }: {
  model?: string; projectId?: string; className?: string;
  /** The folder the chat box keeps its settings under (the pane's project id). `projectId` is the
   *  FEED's id, which carries an "<engine>--" prefix for an alternate engine. */
  folderId?: string;
  /** the console look: monospace, a ✻ instead of a chip icon, the id rather than a title */
  cli?: boolean;
}) {
  const [model, setModel] = useState(modelProp || "");
  const [tick, setTick] = useState(0);

  useEffect(() => {
    if (modelProp !== undefined) { setModel(modelProp); return; }
    if (!projectId) return;
    setModel("");
    let alive = true;
    const stop = pollWhileVisible(() => api.missionContext(projectId).then((c) => alive && setModel(c.model || "")).catch(() => {}), 10000);
    return () => { alive = false; stop(); };
  }, [modelProp, projectId]);

  // Re-read the chat box's choice the moment it is written (PREFS_EVENT on this page, "storage"
  // from another window), with a slow re-read as the net for any writer that bypasses sendPrefs.
  useEffect(() => {
    const bump = () => setTick((t) => t + 1);
    window.addEventListener(PREFS_EVENT, bump);
    window.addEventListener("storage", bump);
    const iv = window.setInterval(() => { if (!document.hidden) bump(); }, 10000);
    return () => {
      window.removeEventListener(PREFS_EVENT, bump);
      window.removeEventListener("storage", bump);
      window.clearInterval(iv);
    };
  }, []);

  // THIS pane's settings, the ones its own chat box sends: the folder's model and that model's own
  // effort. This read the agent-wide keys - the last choice made in ANY folder - so the header said
  // "high" above a chat box set to max. The engine is the feed's (a "kimi--" feed shows Kimi's).
  const folder = folderId || projectId || "";
  const agentSel = feedAgent(projectId || folder, folder);
  const selModel = readPref("model", folder, agentSel, "default");
  const fallbackName = agentSel === "kimi" ? "Kimi K3" : agentSel === "codex" ? "Codex" : agentSel === "deepseek-harness" ? "DeepSeek V4.1 Flash" : agentSel === "antigravity" ? "Antigravity" : "Claude";
  const ran = friendlyModel(model);                                    // what answered last
  const chosen = selModel !== "default" ? friendlyModel(selModel) || selModel : "";  // what the next message uses
  const header = modelProp === undefined;
  const name = (header ? chosen || ran : ran || chosen) || fallbackName;
  const eff = readEffort(folder, agentSel, selModel);
  const effLabel = EFFORT_LABEL[eff] || "";
  const other = header ? ran : chosen;
  const otherNote = other && other !== name
    ? (header ? `\nThe last answer came from ${other}.` : `\nThe chat box is set to ${other}; the next message uses it.`)
    : "";
  void tick; // re-read localStorage on every change of the chat box's choice

  return (
    <span className={cls("inline-flex items-center gap-1 text-[11px] whitespace-nowrap",
      cli && "font-mono",
      // In the pane header it is a chip, like the project beside it (2026-11-22, the owner's layout).
      header && !cli && "shrink-0 h-5 px-1.5 rounded border border-line bg-panel2/60",
      className)}
      title={`Model: ${name}${effLabel ? ` · effort: ${effLabel}` : ""}${otherNote}`}>
      {/* the console prints the star, not a chip icon */}
      {cli ? <span className="text-brand shrink-0 select-none">✻</span>
           : header ? <Sparkles size={11} className="text-accent shrink-0" />
           : <Cpu size={11} className="text-brand shrink-0" />}
      <span className={cls(cli ? "text-text/85" : "text-text/85 font-medium")}>
        {cli ? name.toLowerCase().replace(/\s+/g, "-") : name}
      </span>
      {effLabel && <span className="text-muted/70">· {cli ? effLabel.toLowerCase() : effLabel}</span>}
    </span>
  );
}
