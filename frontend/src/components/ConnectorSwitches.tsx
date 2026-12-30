import { useEffect } from "react";
import { ChevronRight, Plug } from "lucide-react";
import { loadConnectors, openConnectors, useConnectors } from "./connectors";

/** The Connectors line of the chat settings: how many this project uses, and the way to the panel. */
export function ConnectorSwitches({ projectId, name }: { projectId: string; name?: string }) {
  const rows = useConnectors((s) => s.by[projectId]?.rows);
  useEffect(() => { void loadConnectors(projectId); }, [projectId]);
  return (
    <button className="w-full flex items-center gap-2 rounded-md border border-line bg-panel2/40 px-2 py-1.5 hover:bg-panel2"
      data-connector-switches onClick={() => openConnectors(projectId, name)}>
      <Plug size={14} className="shrink-0 text-brand" />
      <span className="text-left">
        <span className="block text-xs font-medium">Connectors</span>
        <span className="block text-[10px] leading-tight text-muted/70">{rows ? `${rows.filter((r) => r.on).length} of ${rows.length} on in this project` : "MCP servers of this project"}</span>
      </span>
      <ChevronRight size={14} className="ml-auto text-muted" />
    </button>
  );
}
