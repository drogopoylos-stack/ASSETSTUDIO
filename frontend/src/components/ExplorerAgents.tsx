import { useState, useSyncExternalStore } from "react";
import { createPortal } from "react-dom";
import { Bot, X } from "lucide-react";
import type { AgentInfo, WorkspaceRoot } from "../types";

export function agentColor(id:string, fallback="#8b8b8b") {
  if (id==="codex") return "#10b981";
  if (id==="claude") return "#d97757";
  if (id==="river" || id==="deepseek" || id==="deepseek-harness") return "#4d8dff";
  return fallback;
}

// Brand artwork from @lobehub/icons-static-svg 1.107.0 (public/agent-icons/LICENSE.txt).
export function AgentMark({id,color,size=16}:{id:string;color?:string;size?:number}) {
  const icon = id === "river" || id === "deepseek-harness" ? "deepseek" : id;
  if (!["claude","codex","deepseek"].includes(icon))
    return <Bot size={size} style={{color}} className="shrink-0"/>;
  const mask = "url(/agent-icons/" + icon + ".svg) center / contain no-repeat";
  const tint = agentColor(id,color);
  return <span aria-hidden data-agent-icon={id} className="inline-block shrink-0"
    style={{width:size,height:size,backgroundColor:tint,mask,WebkitMask:mask}}/>;
}

const defaults = "ws-visible-agents";
const initial = JSON.stringify(["claude","codex","deepseek-harness"]);
const event = "ws-agent-visibility";
function subscribe(refresh:()=>void) {
  window.addEventListener(event,refresh);
  window.addEventListener("storage",refresh);
  return ()=>{window.removeEventListener(event,refresh);window.removeEventListener("storage",refresh);};
}
function read(key:string) {
  const value = localStorage.getItem(key);
  if (value) {
    try {
      const ids = JSON.parse(value);
      if (Array.isArray(ids) && ids.every(id=>typeof id==="string")) return value;
    } catch { /* use defaults */ }
  }
  return null;
}
export function useVisibleAgents(root?:WorkspaceRoot) {
  const key = root ? defaults+":"+root.id : defaults;
  const global = useSyncExternalStore(subscribe,()=>read(defaults) ?? initial);
  const own = useSyncExternalStore(subscribe,()=>read(key));
  const ids:string[] = JSON.parse(own ?? global);
  return {ids,custom:!!root && own!==null,key};
}

export function ExplorerAgents({agents,root,onClose,onSave}:{
  agents:AgentInfo[];root?:WorkspaceRoot;onClose:()=>void;onSave?:()=>void;
}) {
  const {ids,custom,key}=useVisibleAgents(root);
  const [selected,setSelected]=useState(ids);
  function save(list:string[] | null) {
    if(list===null)localStorage.removeItem(key);
    else localStorage.setItem(key,JSON.stringify(list));
    window.dispatchEvent(new Event(event));
    onSave?.();
    onClose();
  }
  return createPortal(<div className="fixed inset-0 z-[160] grid place-items-center bg-black/55"
    onMouseDown={e=>{if(e.target===e.currentTarget)onClose();}}
    onKeyDown={e=>{if(e.key==="Escape"){e.stopPropagation();onClose();}}}>
    <div role="dialog" aria-label="Explorer agents" className="card w-[360px] max-w-[94vw] max-h-[85vh] overflow-auto p-4 text-xs">
      <div className="flex items-center gap-2 mb-2"><Bot size={16} className="text-brand"/>
        <strong className="truncate flex-1 text-sm">{root ? root.name : "Default Explorer agents"}</strong>
        <button autoFocus title="Close" onClick={onClose}><X size={15}/></button>
      </div>
      <p className="text-muted mb-3">{root ? "Choose chat shortcuts for this workspace only." : "Choose the shortcuts shown under workspaces that use defaults."} Hiding a shortcut keeps its chats.</p>
      {agents.filter(a=>a.streams).map(a=><label key={a.id} className="flex items-center gap-2 px-2 py-2 rounded cursor-pointer hover:bg-panel2">
        <AgentMark id={a.id} color={a.color}/><span className="flex-1 truncate">{a.name}</span>
        <input type="checkbox" className="accent-brand" checked={selected.includes(a.id)}
          onChange={e=>setSelected(e.target.checked?[...selected,a.id]:selected.filter(id=>id!==a.id))}/>
      </label>)}
      <div className="mt-3 pt-3 border-t border-line flex items-center gap-2">
        {custom && <button className="text-brand" onClick={()=>save(null)}>Use defaults</button>}
        <button className="ml-auto btn-ghost" onClick={onClose}>Cancel</button>
        <button className="btn-primary" onClick={()=>save(selected)}>Save</button>
      </div>
    </div>
  </div>,document.body);
}
