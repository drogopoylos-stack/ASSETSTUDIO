import { useCallback, useEffect, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { ChevronDown, ChevronRight, Eye, EyeOff, FolderPlus, MoreHorizontal, Plus, Trash2, X } from "lucide-react";
import type { AgentInfo, Session, WorkspaceRoot } from "../types";
import { agentColor, AgentMark, useVisibleAgents } from "./ExplorerAgents";
import { api } from "../api/client";
import { cls, timeAgo } from "./ui";

type Group = { id: string; name: string; color: string; paths: string[]; closed?: boolean };
const norm = (p: string) => p.replace(/\\/g, "/").toLowerCase();
const palette = ["#699dff","#40c897","#f2ac55","#be94ff","#f2799e","#59cadd"];
function useSaved<T>(key: string, initial: T) {
  const [value,set] = useState<T>(() => { try { return JSON.parse(localStorage.getItem(key) || "null") ?? initial; } catch { return initial; } });
  useEffect(() => { localStorage.setItem(key,JSON.stringify(value)); },[key,value]);
  return [value,set] as const;
}

type DropOptions = {
  dragType:string;
  onMove:(path:string,anchor:string,after:boolean)=>void;
};
type ZoneProps = DropOptions & {
  name:string; color:string; children:ReactNode; className?:string;
};

// Keep the preview out of normal flow so it never pushes the target away from the cursor.
export function ProjectDropZone({name,color,children,className,dragType,onMove}:ZoneProps) {
  const [line,setLine]=useState<number|null>(null);
  useEffect(()=>{
    const clear=()=>setLine(null);
    window.addEventListener("dragend",clear);
    return ()=>window.removeEventListener("dragend",clear);
  },[]);
  function point(e:React.DragEvent<HTMLDivElement>) {
    if (!e.dataTransfer.types.includes(dragType)) return;
    e.preventDefault();
    e.stopPropagation();
    e.dataTransfer.dropEffect="move";
    const box=e.currentTarget.getBoundingClientRect();
    const rows=e.currentTarget.querySelectorAll<HTMLElement>("[data-project-path]");
    const row=(e.target as Element).closest<HTMLElement>("[data-project-path]");
    const anchor=row || rows[rows.length-1];
    const rect=anchor?.getBoundingClientRect();
    const after=!row || e.clientY >= rect.top+rect.height/2;
    const y=rect ? (after ? rect.bottom : rect.top)-box.top : box.height-2;
    return {path:anchor?.dataset.projectPath || "",after,y:Math.round(y)};
  }
  return <div className={cls("relative rounded-md transition-colors duration-100", className)}
    style={line===null ? undefined : {backgroundColor:color+"1c",boxShadow:"inset 0 0 0 1px "+color}}
    onDragOver={e=>{const target=point(e);if(target)setLine(target.y);}}
    onDragLeave={e=>{if(!e.currentTarget.contains(e.relatedTarget as Node|null))setLine(null);}}
    onDrop={e=>{
      const target=point(e);
      setLine(null);
      if(!target)return;
      const path=e.dataTransfer.getData(dragType);
      if(path)onMove(path,target.path,target.after);
    }}>
    {children}
    {line!==null && <div className="absolute pointer-events-none z-20 h-0.5 left-1 right-1 rounded-full"
      style={{top:line-1,background:color}}>
      <span className="absolute w-1.5 h-1.5 -left-0.5 -top-0.5 rounded-full" style={{background:color}}/>
      <span className={cls("absolute right-0 max-w-[85%] truncate px-1.5 rounded text-[10px] font-medium bg-panel border",line<20?"top-0":"bottom-0")}
        style={{borderColor:color}}>Move to {name}</span>
    </div>}
  </div>;
}

export function useProjectGroups(roots: WorkspaceRoot[]) {
  const [groups,setGroups] = useSaved<Group[]>("ws-categories", []);
  const [open,setOpen] = useSaved("ws-categories-open",true);
  const [names,setNames] = useSaved("ws-categories-names",true);
  const [expanded,setExpanded] = useSaved<string[]>("ws-agent-rows",[]);
  const [edit,setEdit] = useState<Group>();
  const [target,setTarget] = useState<WorkspaceRoot>();
  const [search,setSearch] = useState("");
  const groupOf = useCallback((path: string) => groups.find(g => g.paths.includes(norm(path))), [groups]);
  const isExpanded = (r: WorkspaceRoot) => expanded.includes(norm(r.path));
  const toggle = (r: WorkspaceRoot) => setExpanded(prev => prev.includes(norm(r.path)) ?
    prev.filter(p => p !== norm(r.path)) : [...prev,norm(r.path)]);
  const create = (r?: WorkspaceRoot) => {
    setSearch(""); setTarget(undefined);
    setEdit({id:crypto.randomUUID(), name:"",color:palette[groups.length % palette.length],paths:r?[norm(r.path)]:[]});
  };
  function assign(path: string, id: string) {
    const key = norm(path);
    setGroups(prev => prev.map(g => ({ ...g, paths: [...g.paths.filter(p => p !== key), ...(g.id === id ? [key] : [])],
      closed:g.id === id ? false : g.closed })));
    setOpen(true);
  }
  function save() {
    if (!edit?.name.trim()) return;
    const updated = {...edit,name:edit.name.trim(),closed:false};
    setGroups(prev => [...prev.filter(g => g.id !== edit.id).map(g => ({...g,paths:g.paths.filter(p => !updated.paths.includes(p))})),updated]);
    setEdit(undefined); setOpen(true);
  }
  const visibilityButton = !!groups.length && (
    <button className="p-1 rounded hover:bg-panel2 text-muted hover:text-text"
      title={names ? "Hide category headers" : "Show category headers"}
      aria-pressed={!names} onClick={()=>setNames(!names)}>
      {names ? <Eye size={14}/> : <EyeOff size={14}/>}
    </button>
  );
  function sections(render:(rows: WorkspaceRoot[]) => ReactNode, {dragType,onMove}:DropOptions) {
    const flat=!names && groups.length>0;
    return <>
      {!flat && (
      <div className="flex items-center px-2 gap-2 text-muted text-[10px] py-1">
        <button className="flex items-center gap-1 uppercase tracking-wide flex-1 hover:text-text" onClick={()=>setOpen(!open)}>
          {open?<ChevronDown size={11}/>:<ChevronRight size={11}/>} Categories <span>{groups.length}</span>
        </button>
        <button title="New category" onClick={()=>create()}><Plus size={14}/></button>
      </div>
      )}
      {(flat || open) && groups.map(g => {
        const rows=roots.filter(r=>g.paths.includes(norm(r.path)));
        if(flat && !rows.length)return null;
        return <ProjectDropZone key={g.id} name={g.name} color={g.color} dragType={dragType}
          className={flat ? "pl-1" : "pl-1 py-0.5"}
          onMove={(path,anchor,after)=>{
            if(groupOf(path)?.id!==g.id)assign(path,g.id);
            onMove(path,anchor,after);
          }}>
          {!flat && <div className="flex items-center rounded-md px-1.5 hover:bg-panel2 group">
            <button title={g.name + " · Drop a project here"} className="flex-1 min-w-0 flex gap-1.5 items-center text-xs py-1"
              onClick={()=>setGroups(prev=>prev.map(x=>x.id===g.id?{...x,closed:!g.closed}:x))}>
              {g.closed?<ChevronRight size={11}/>:<ChevronDown size={11}/>}
              <span className="h-2 w-2 rounded-sm shrink-0" style={{background:g.color}}/>
              <span className="truncate">{g.name}</span>
              <span className="text-[10px] text-muted">{rows.length}</span>
            </button>
            <button title="Edit category and projects" className="text-muted hover:text-text" onClick={()=>{setSearch("");setEdit(g);}}><MoreHorizontal size={15}/></button>
          </div>}
          {(flat || !g.closed) && <div className={flat ? "" : "ml-2"}>{render(rows)}</div>}
        </ProjectDropZone>;
      })}
    </>;
  }
  const dialog = (target || edit) && createPortal(
    <div className="fixed inset-0 z-[120] bg-black/55 grid place-items-center" onMouseDown={e=>{if(e.target===e.currentTarget){setEdit(undefined);setTarget(undefined);}}}>
      <div className="card w-[410px] max-w-[95vw] p-4 flex flex-col gap-3 max-h-[78vh] text-xs shadow-xl">
        <div className="flex items-center gap-2"><FolderPlus size={16} className="text-brand"/>
          <strong className="flex-1 truncate text-sm">{target ? target.name : "Project category"}</strong>
          <button onClick={()=>{setEdit(undefined);setTarget(undefined);}}><X size={15}/></button>
        </div>
        {target && <div className="overflow-auto">
          {[...groups,{id:"",name:"Uncategorized",color:"#777"}].map(g=>
            <button key={g.id} className="flex items-center gap-2 w-full p-2 rounded hover:bg-panel2" onClick={()=>{assign(target.path,g.id);setTarget(undefined);}}>
              <span className="w-2 h-2 rounded-full" style={{background:g.color}}/>{g.name}
              {(groupOf(target.path)?.id || "")===g.id && <span className="ml-auto text-brand">Current</span>}
            </button>)}
          <button className="text-brand p-2" onClick={()=>create(target)}>+ New category</button>
        </div>}
        {edit && <>
          <input autoFocus className="input" placeholder="Sites, games, programs..." maxLength={50} value={edit.name} onChange={e=>setEdit({...edit,name:e.target.value})}/>
          <div className="flex items-center gap-3">{palette.map(c=><button key={c} title={c} style={{background:c}}
            className={cls("h-4 w-4 rounded-full",edit.color===c && "ring-2 ring-offset-2 ring-offset-panel ring-text")} onClick={()=>setEdit({...edit,color:c})}/>)}
            <input type="color" title="Custom color" className="w-6 h-6 bg-transparent" value={edit.color} onChange={e=>setEdit({...edit,color:e.target.value})}/>
          </div>
          <input className="input" placeholder="Find projects" type="search" value={search} onChange={e=>setSearch(e.target.value)}/>
          <div className="overflow-y-auto min-h-0">
            {roots.filter(r=>(r.name+" "+r.path).toLowerCase().includes(search.toLowerCase())).map(r=>{
              const path=norm(r.path), checked=edit.paths.includes(path);
              return <label key={path} title={r.path} className="flex gap-2 p-2 rounded hover:bg-panel2 items-center">
                <input type="checkbox" checked={checked} onChange={()=>setEdit({...edit,paths:checked?edit.paths.filter(p=>p!==path):[...edit.paths,path]})}/>
                <span className="truncate flex-1">{r.name}</span><span className="text-muted">{groupOf(path)?.name}</span>
              </label>;
            })}
          </div>
          <p className="text-muted">One category per project. Files stay where they are.</p>
          <div className="flex items-center">
            {groups.some(g=>g.id===edit.id) && <button className="flex gap-1 items-center text-danger" onClick={()=>{setGroups(groups.filter(g=>g.id!==edit.id));setEdit(undefined);}}><Trash2 size={12}/> Delete category</button>}
            <button className="ml-auto btn-primary" disabled={!edit.name.trim()} onClick={save}>Save category</button>
          </div>
        </>}
      </div>
    </div>,document.body);
  return { visibilityButton,sections,dialog,groupOf,toggle,isExpanded,setTarget,removeFromCategory:(path:string)=>assign(path,""),rename:(old:string,next:string)=>{
    setGroups(prev=>prev.map(g=>({...g,paths:g.paths.map(p=>p===old?next:p)})));
    setExpanded(prev=>prev.map(p=>p===old?next:p));
  }};
}

export const CHAT_DND = "application/x-studio-agent-chat";
export function ProjectChats({root,onPick,busy,selected,agents,manage,onDragChat,onOpenAll}: {
  root:WorkspaceRoot; busy?:string; selected?:string; agents:AgentInfo[]; manage:()=>void;
  onPick:(agent:string,session?:Session)=>void;
  onDragChat:(e:React.DragEvent,agents:AgentInfo[],session?:Session)=>void;
  onOpenAll:(agents:AgentInfo[])=>void;
}) {
  const {ids}=useVisibleAgents(root);
  const visible=agents.filter(a=>a.streams && ids.includes(a.id));
  const [sessions,setSessions]=useState<Record<string,Session[]>>({});
  const [open,setOpen]=useState("");
  const [error,setError]=useState(false);
  const openVisible=visible.some(a=>a.id===open);
  useEffect(()=>{
    if(!openVisible)return;
    let alive=true;
    const load=()=>api.missionSessions((open==="claude"?"":open+"--")+root.id).then(r=>{
      if(alive){setError(false);setSessions(prev=>({...prev,[open]:r.sessions}));}
    }).catch(()=>{if(alive)setError(true);});
    load();const timer=setInterval(load,10000);
    return ()=>{alive=false;clearInterval(timer);};
  },[open,openVisible,root.id]);
  return <div className="ml-3 pl-1 border-l border-line text-[11px]">
    {!visible.length && <button className="text-brand p-1" onClick={manage}>+ Add agents</button>}
    {visible.map(a=>{
      const current = selected === a.id;
      const color = agentColor(a.id,a.color);
      return <div key={a.id}>
        <div draggable title={"Drag "+a.name+" into a pane"} onDragStart={e=>onDragChat(e,[a])}
          className={cls("flex items-center gap-1 px-1 py-1 rounded transition-colors cursor-grab active:cursor-grabbing",
          current ? "text-text font-medium" : "text-muted hover:bg-panel2 hover:text-text")}
          style={current ? {backgroundColor:`color-mix(in srgb, ${color} 17%, transparent)`,boxShadow:`inset 2px 0 ${color}`} : undefined}>
          <button title="Show conversations" onClick={()=>setOpen(open===a.id?"":a.id)}>{open===a.id?<ChevronDown size={12}/>:<ChevronRight size={12}/>}</button>
          <button aria-current={current ? "true" : undefined} className="flex gap-1 items-center flex-1 truncate" onClick={()=>onPick(a.id)}>
            <AgentMark id={a.id} color={a.color} size={15}/><span className="truncate">{a.name}</span>
          </button>
          {busy===a.id && <span className="animate-pulse rounded-full w-1.5 h-1.5" style={{background:color}}/>}
        </div>
        {open===a.id && <div className="ml-4 border-l border-line pl-1">
          {!sessions[a.id] && !error && <span className="text-muted">Loading...</span>}
          {!sessions[a.id]?.length && sessions[a.id] && <span className="text-muted">No conversations yet</span>}
          {sessions[a.id]?.map(s=><button key={s.id} draggable onDragStart={e=>onDragChat(e,[a],s)} title={s.title} className="flex w-full items-center gap-1 py-1 px-1 rounded hover:bg-panel2 text-left" onClick={()=>onPick(a.id,s)}>
            <span className={cls("truncate flex-1",s.active?"text-brand":"text-muted")}>{s.title || "Untitled"}</span>
            <span className="text-muted text-[9px]">{timeAgo(s.ts)}</span>
          </button>)}
        </div>}
      </div>;
    })}
    {visible.length>1 && <button draggable onDragStart={e=>onDragChat(e,visible)}
      onClick={()=>onOpenAll(visible)} title="Open all visible agents in separate panes. Drag to choose the first pane."
      className="flex items-center gap-1.5 px-1.5 py-1 text-muted hover:text-brand rounded hover:bg-panel2 w-full cursor-grab active:cursor-grabbing">
      <Plus size={12}/>Open all in panes <span className="ml-auto opacity-70">{visible.length}</span>
    </button>}
    {error && <span className="text-warn">Could not load chats</span>}
  </div>;
}
