import { useEffect, useMemo, useState, useRef } from "react";
import { ArrowLeft, ArrowUpRight, BookOpen, Clock3, FileText, LayoutDashboard, Server, PanelLeftClose, PanelLeftOpen, ChevronRight, Plus, RefreshCw } from "lucide-react";
import LandingPage from "./LandingPage";
import Dashboard from "./Dashboard";
import IncidentModal from "./IncidentModal";
import ChatAssistant from "./ChatAssistant";
import Brand from "./Brand";
import { createIncident, getHealth, getIncident, getIncidentStatus, getServiceMetrics, investigateService } from "./api";
import { DEMO_WINDOW, SERVICE, normalizeIncident, number } from "./incidentData";
import "./App.css";

const RECENT_KEY = "opspilot-recent-incidents-v2";
function readHistory(){try{const value=JSON.parse(localStorage.getItem(RECENT_KEY)||"[]");return Array.isArray(value)?value.filter(x=>typeof x.id==="string"):[]}catch{return []}}
const sleep = ms => new Promise(resolve=>setTimeout(resolve,ms));
export default function App(){
  const [page,setPage]=useState("landing"),[view,setView]=useState("dashboard"),[tab,setTab]=useState("Overview"),[modal,setModal]=useState(false),[collapsed,setCollapsed]=useState(false),[assistantOpen,setAssistantOpen]=useState(false);
  const [telemetry,setTelemetry]=useState(null),[health,setHealth]=useState("checking"),[raw,setRaw]=useState(null),[status,setStatus]=useState(null),[busy,setBusy]=useState(false),[error,setError]=useState(""),[history,setHistory]=useState(readHistory);
  const [service,setService]=useState(SERVICE);
  const activeRun=useRef(false);
  const activeTelemetry=telemetry?.service===service?telemetry:null;
  const data=useMemo(()=>normalizeIncident(raw,activeTelemetry),[raw,activeTelemetry]);
  useEffect(()=>{try{localStorage.setItem(RECENT_KEY,JSON.stringify(history.slice(0,30)))}catch{/* persistence unavailable */}},[history]);
  useEffect(()=>{if(page!=="workspace")return;const controller=new AbortController();getHealth(controller.signal).then(()=>setHealth("online")).catch(e=>{if(e.name!=="AbortError")setHealth("offline")});getServiceMetrics(service,controller.signal).then(result=>{if(!controller.signal.aborted)setTelemetry({...result,service})}).catch(e=>{if(e.name!=="AbortError"&&!controller.signal.aborted)setTelemetry({service,metrics:[],error:e.message})});return()=>controller.abort()},[page,service]);
  function remember(id,title,statusValue,service=SERVICE){if(!id)return;setHistory(old=>[{id,title,status:statusValue,service,updatedAt:new Date().toISOString()},...old.filter(x=>x.id!==id)].slice(0,30))}
  async function refresh(){if(activeRun.current)return;activeRun.current=true;setBusy(true);setError("");try{await getHealth();setHealth("online");const result=await getServiceMetrics(service);setTelemetry({...result,service});if(data?.id||status?.incident_id){const r=await getIncident(data?.id??status.incident_id);setRaw(r.status==="COMPLETED"?r:null);setStatus(r);remember(r.incident_id,r.description??data?.description??"Incident",r.status,r.service);if(r.status==="FAILED")setError(r.error||"Investigation failed.");else if(r.status!=="COMPLETED")setError("Incident is still processing. Refresh to check again.")}}catch(e){setError(e.message);setHealth("offline")}finally{setBusy(false);activeRun.current=false}}
  async function runIncident(payload){
    if(activeRun.current)return;activeRun.current=true;setBusy(true);setModal(false);setPage("workspace");setView("dashboard");setTab("Overview");setError("");setRaw(null);setService(payload.service);setStatus({stage:"SUBMITTING"});
    let id=null;
    try{
      if(payload.file){const response=await investigateService(payload.service,payload.file);id=response.incident_id;const persisted=id?await getIncident(id):response;setRaw(persisted);setStatus({status:"COMPLETED",stage:"REPORT_GENERATED"});remember(id,payload.description,"COMPLETED",payload.service)}
      else{
        const created=await createIncident(payload);id=created.incident_id;remember(id,payload.description,created.status,payload.service);setStatus(created);
        let complete=false;
        for(let i=0;i<60;i++){const current=await getIncidentStatus(id);setStatus(current);if(["COMPLETED","FAILED"].includes(current.status)){const result=await getIncident(id);remember(id,payload.description,current.status,payload.service);if(current.status==="FAILED")throw new Error(current.error||"Investigation failed.");setRaw(result);complete=true;break}await sleep(750)}
        if(!complete)throw new Error("This incident is still processing. Open Incident history to check its status. It was not cancelled on the server.");
      }
      // Telemetry follows the selected service via the effect above.
    }catch(e){setError(e.message);if(!id)setStatus(null)}finally{setBusy(false);activeRun.current=false}
  }
  function demo(){runIncident({service:SERVICE,description:"High API latency and database query degradation",severity:"high",...DEMO_WINDOW,metadata:{source:"demo"}})}
  function navigate(next){setView(next);if(next==="dashboard")setTab("Overview");if(next==="runbooks"){setView("dashboard");setTab("Runbooks")}}
  async function openIncident(entry){if(activeRun.current)return;setError("");setBusy(true);activeRun.current=true;try{const result=await getIncident(entry.id);setService(result.service??entry.service??SERVICE);setRaw(result.status==="COMPLETED"?result:null);setStatus(result);setView("dashboard");setTab("Overview");remember(result.incident_id,entry.title,result.status,result.service);if(result.status==="FAILED")setError(result.error||"Investigation failed.");if(result.status!=="COMPLETED"&&result.status!=="FAILED")setError("Incident is still processing. Click Refresh to check again.")}catch(e){setError(e.message)}finally{setBusy(false);activeRun.current=false}}
  if(page==="landing")return <LandingPage onStart={()=>{setPage("workspace");setView("dashboard")}} onDemo={demo}/>;
  const nav=[{id:"dashboard",label:"Overview",icon:LayoutDashboard},{id:"history",label:"Incident history",icon:Clock3},{id:"services",label:"Services",icon:Server},{id:"runbooks",label:"Runbooks",icon:BookOpen}];
  return <div className={`workspace ${collapsed?"sidebar-collapsed":""}`}>
    <aside className="sidebar"><div className="sidebar-top"><Brand onClick={()=>{if(!busy){setPage("landing");setAssistantOpen(false)}}} compact={collapsed}/><button className="icon-button sidebar-toggle" title={collapsed?"Expand sidebar":"Collapse sidebar"} aria-label={collapsed?"Expand sidebar":"Collapse sidebar"} onClick={()=>setCollapsed(v=>!v)}>{collapsed?<PanelLeftOpen size={17}/>:<PanelLeftClose size={17}/>}</button></div>
      <button className="sidebar-new" onClick={()=>setModal(true)} disabled={busy}><Plus size={18}/><span>New incident</span></button>
      <nav aria-label="Workspace navigation">{nav.map(n=>{const Icon=n.icon;const active=n.id===view&&!(view==="dashboard"&&tab==="Runbooks")||n.id==="runbooks"&&view==="dashboard"&&tab==="Runbooks";return <button title={n.label} key={n.id} onClick={()=>navigate(n.id)} className={`sidebar-link ${active?"active":""}`} aria-current={active?"page":undefined}><Icon size={19}/><span>{n.label}</span></button>})}</nav>
      {!collapsed&&history.length>0&&<div className="sidebar-recent"><span>Recent investigations</span>{history.slice(0,3).map(x=><button key={x.id} disabled={busy} title={x.title} onClick={()=>openIncident(x)}><FileText size={14}/><span>{x.title}</span><ChevronRight size={12}/></button>)}</div>}
      <div className="sidebar-bottom"><div className="connection"><span className={`connection-dot ${health==="online"?"connected":""}`}/><div><strong>{health==="online"?"API connected":health==="offline"?"API unavailable":"Checking API"}</strong><span>Local investigation workspace</span></div></div><button className="sidebar-link home-link" onClick={()=>{if(!busy){setPage("landing");setAssistantOpen(false)}}} disabled={busy}><ArrowLeft size={17}/><span>Back to home</span></button></div>
    </aside>
    <main className="workspace-main">
      {view==="dashboard"&&<Dashboard data={data} telemetry={activeTelemetry} service={service} status={status} busy={busy} error={error} onNew={()=>setModal(true)} onDemo={demo} tab={tab} setTab={setTab} onRefresh={refresh}/>}
      {view==="history"&&<><div className="page-heading"><div><h1>Incident history</h1><p>Investigations opened on this device. Select an incident to retrieve its persisted report.</p></div><button className="primary" onClick={()=>setModal(true)} disabled={busy}><Plus size={17}/> New incident</button></div>{error&&<div className="error-banner" role="alert">{error}</div>}<article className="panel history-panel">{history.length?<div className="table-scroll"><table><thead><tr><th>Incident</th><th>Service</th><th>Status</th><th>Last accessed</th><th></th></tr></thead><tbody>{history.map(x=><tr key={x.id}><td><strong>{x.title}</strong><span className="row-secondary">{x.id.slice(0,8)}</span></td><td>{x.service}</td><td><span className={`badge ${x.status==="COMPLETED"?"success":x.status==="FAILED"?"danger":"warning"}`}>{x.status}</span></td><td>{new Date(x.updatedAt).toLocaleString()}</td><td><button className="secondary small" disabled={busy} onClick={()=>openIncident(x)}>Open <ChevronRight size={15}/></button></td></tr>)}</tbody></table></div>:<div className="panel-empty"><Clock3 size={30}/><p>No investigations on this device yet.</p><button className="secondary" onClick={demo}>Run demo investigation</button></div>}</article></>}
      {view==="services"&&<><div className="page-heading"><div><h1>Services</h1><p>Available local observability fixtures.</p></div><button className="secondary" disabled={busy} onClick={refresh}><RefreshCw size={16}/> Refresh</button></div><>{[...new Set([SERVICE,service,...history.map(x=>x.service)].filter(Boolean))].map(name=><article key={name} className="panel service-card"><div className="service-symbol"><Server size={23}/></div><div><h2>{name}</h2><p>{name===SERVICE?"Demo service":"Previously selected service"}</p></div><div className="service-latest"><span>Latest p95</span><strong>{name===service?number(activeTelemetry?.metrics?.at(-1)?.p95_ms,"ms"):"—"}</strong></div><button className="secondary" disabled={busy} onClick={()=>{if(name!==service){setService(name);setRaw(null);setStatus(null);setError("")}navigate("dashboard")}}>View overview <ArrowUpRight size={16}/></button></article>)}</></>}
    </main>
    {modal&&<IncidentModal initialService={service} onClose={()=>setModal(false)} onSubmit={runIncident}/>}
    <ChatAssistant key={service+":"+(data?.id??"none")} data={data} telemetry={activeTelemetry} service={service} open={assistantOpen} setOpen={setAssistantOpen}/>
  </div>;
}
