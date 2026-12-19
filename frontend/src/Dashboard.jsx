import { getDiagnosticReviews, submitDiagnosticReview, getJobAudit } from "./api";
import { useState } from "react";
import { Activity, ArrowDownRight, ArrowUpRight, AlertCircle, AlertTriangle, BookOpen, CalendarClock, CheckCircle2, ChevronRight, Clock3, Cpu, Database, FileText, GitCommitHorizontal, MemoryStick, Search, ShieldCheck, CircleDot, Layers, TerminalSquare, TrendingUp } from "lucide-react";
import { METRICS, number, timestamp } from "./incidentData";
import { searchRunbooks } from "./api";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

const icons = { latency: Activity, database: Database, error: AlertCircle, cpu: Cpu, memory: MemoryStick };
function MetricCard({ metric, observations = [] }) {
  const Icon = icons[metric.icon] || Activity;
  const values = observations.map(p => p[metric.key]).filter(Number.isFinite);
  const max = Math.max(...values, 1), min = Math.min(...values, max);
  const points = values.map((v, i) => `${i / Math.max(values.length - 1, 1) * 100},${25 - (v-min)/Math.max(max-min,1)*20}`).join(" ");
  const tone = metric.anomaly ? "bad" : metric.current != null && !metric.reported ? "good" : "neutral";
  return <article className="metric-card" aria-label={metric.title}>
    <div className="metric-label"><span><Icon size={15}/>{metric.title}</span>{metric.current != null && <span className={`metric-dot ${tone}`}/>}</div>
    <strong className={`metric-value ${metric.anomaly?"bad-text":""}`}>{number(metric.current,metric.unit)}</strong>
    <div className="metric-foot"><span>{metric.reported?"Reported · unverified":metric.baseline != null ? "Baseline " + number(metric.baseline,metric.unit) : "No baseline"}</span>{metric.change != null && Number.isFinite(metric.change) && <span className={metric.anomaly ? "bad-text":"muted"}>{metric.change>=0?<ArrowUpRight size={12}/>:<ArrowDownRight size={12}/>} {Math.abs(metric.change).toFixed(1)}%</span>}</div>
    {values.length > 1 && <svg viewBox="0 0 100 28" className="sparkline" aria-hidden="true"><polyline points={points} fill="none" stroke={metric.anomaly?"#ed8ca0":"#87d9dc"} strokeWidth="1.7" strokeLinejoin="round"/></svg>}
  </article>;
}
function LatencyChart({ observations, deployment, window }) {
  const [series, setSeries] = useState("both");
  const [hover, setHover] = useState(null);
  const width = 720, height = 250, x0 = 52, x1 = 698, y0 = 25, y1 = 208;
  const valid = observations.filter(p => Number.isFinite(Date.parse(p.timestamp)));
  const values = valid.flatMap(p => [p.p95_ms,p.database_latency_ms]).filter(Number.isFinite);
  if (!values.length) return <div className="chart-empty"><Activity size={28}/><p>Latency data will appear after an investigation.</p></div>;
  const max = Math.ceil(Math.max(...values, 100)/500)*500;
  const first = Date.parse(valid[0].timestamp), last = Date.parse(valid.at(-1).timestamp), span = Math.max(last-first,1);
  const x = t => x0 + (Date.parse(t)-first)/span*(x1-x0);
  const y = v => y1-v/max*(y1-y0);
  const path = key => valid.filter(p => Number.isFinite(p[key])).map((p,i) => `${i?"L":"M"}${x(p.timestamp).toFixed(1)},${y(p[key]).toFixed(1)}`).join(" ");
  const dep = deployment?.deployed_at;
  const mark = dep && Date.parse(dep)>=first && Date.parse(dep)<=last;
  const incidentStart = window?.start && Date.parse(window.start)>=first && Date.parse(window.start)<=last;
  const point = hover !== null ? valid[hover] : null;
  const tickIndices = [...new Set([0, Math.floor((valid.length-1)/3), Math.floor((valid.length-1)*2/3),valid.length-1])];
  return <div className="chart-body">
    <div className="chart-legend">
      <button className={series==="both"?"active":""} onClick={()=>setSeries("both")}>Both</button>
      <button className={series==="api"?"active":""} onClick={()=>setSeries("api")}><span className="legend-dot violet"/>API p95</button>
      <button className={series==="db"?"active":""} onClick={()=>setSeries("db")}><span className="legend-dot cyan"/>Database</button>
    </div>
    <svg viewBox={`0 0 ${width} ${height}`} className="latency-chart" aria-label="Time series of API p95 and database latency in milliseconds" role="img" onMouseLeave={()=>setHover(null)}>
      <defs><linearGradient id="chart-fill" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor="#b5a0ff" stopOpacity=".22"/><stop offset="100%" stopColor="#b5a0ff" stopOpacity="0"/></linearGradient></defs>
      {incidentStart && <rect x={x(window.start)} y={y0} width={x1-x(window.start)} height={y1-y0} fill="#9e83ff" opacity=".045"/>}
      {[0,1,2,3,4].map(i=>{const v=max/4*i;return <g key={i}><line x1={x0} x2={x1} y1={y(v)} y2={y(v)} stroke="#262b3a" strokeDasharray="3 5"/><text x={x0-10} y={y(v)+4} textAnchor="end" fill="#8b96ab" fontSize="11">{Math.round(v)}</text></g>})}
      <text x="9" y="13" fill="#8b96ab" fontSize="10">ms</text>
      {mark && <g><line x1={x(dep)} x2={x(dep)} y1={y0} y2={y1} stroke="#e9c37c" opacity=".75" strokeDasharray="4 4"/><text x={Math.min(x(dep)+7,x1-105)} y={y0-7} fill="#e9c37c" fontSize="10">Deploy {deployment.version}</text></g>}
      {series!=="db" && <><path d={path("p95_ms")+` L${x1},${y1} L${x0},${y1} Z`} fill="url(#chart-fill)"/><path d={path("p95_ms")} stroke="#baa5fa" fill="none" strokeWidth="2.8" strokeLinejoin="round" strokeLinecap="round"/></>}
      {series!=="api" && <path d={path("database_latency_ms")} stroke="#7bd7de" fill="none" strokeWidth="2.8" strokeLinejoin="round" strokeLinecap="round"/>}
      {tickIndices.map(i=><text key={i} x={x(valid[i].timestamp)} y={y1+22} fontSize="10" fill="#8b96ab" textAnchor={i===0?"start":i===valid.length-1?"end":"middle"}>{timestamp(valid[i].timestamp).slice(0,5)}</text>)}
      {valid.map((p,i)=><rect key={p.timestamp} x={x(p.timestamp)-13} width="26" y={y0} height={y1-y0} fill="transparent" onMouseEnter={()=>setHover(i)}/>)}
      {point&&<g pointerEvents="none"><line x1={x(point.timestamp)} x2={x(point.timestamp)} y1={y0} y2={y1} stroke="#a2acc2" strokeDasharray="2 3"/><rect x={Math.min(x(point.timestamp)+7,x1-153)} y={y0+10} width="145" height="60" rx="7" fill="#1b2030" stroke="#444d66"/><text x={Math.min(x(point.timestamp)+16,x1-144)} y={y0+26} fill="#d6dce9" fontSize="10">{timestamp(point.timestamp)}</text><text x={Math.min(x(point.timestamp)+16,x1-144)} y={y0+42} fill="#baa5fa" fontSize="11">API: {number(point.p95_ms,"ms")}</text><text x={Math.min(x(point.timestamp)+16,x1-144)} y={y0+57} fill="#7bd7de" fontSize="11">DB: {number(point.database_latency_ms,"ms")}</text></g>}
    </svg>
    <div className="chart-caption"><Clock3 size={13}/> UTC · {valid.length} observations {mark && <span>· Deployment marked</span>}</div>
    <details className="chart-data"><summary>View chart data</summary><div className="table-scroll"><table><thead><tr><th>Time (UTC)</th><th>API p95</th><th>DB latency</th></tr></thead><tbody>{valid.map(p=><tr key={p.timestamp}><td>{timestamp(p.timestamp)}</td><td>{number(p.p95_ms,"ms")}</td><td>{number(p.database_latency_ms,"ms")}</td></tr>)}</tbody></table></div></details>
  </div>;
}
function Hypothesis({ data, onTab }) {
  const h = data?.hypotheses[0];
  const score = h?.confidence?.score;
  return <article className="panel hypothesis">
    <header className="panel-header"><div className="panel-title"><span className="panel-icon"><ShieldCheck size={18}/></span><div><h2>Root cause hypothesis</h2><p>{data?.reportOnly?"Reported symptoms, unverified":"Evidence-based analysis"}</p></div></div>{h&&<span className="badge warning">{data.reportOnly?"Unverified":(h.confidence?.level?.toLowerCase() || "Hypothesis")+" confidence"}</span>}</header>
    {h ? <><p className="hypothesis-copy">{h.hypothesis}</p><div className="score-row"><span>Evidence score</span><strong>{typeof score==="number"?score.toFixed(2):"—"}</strong></div><div className="score-track"><div style={{width:`${Math.max(0,Math.min(1,score??0))*100}%`}}/></div><p className="score-note">Heuristic score, not a probability of correctness.</p><ul className="evidence-list">{(h.support??[]).map(x=><li key={x}>{data.reportOnly?<AlertTriangle size={15}/>:<CheckCircle2 size={15}/>}<span>{x}</span></li>)}</ul>{data.missing.length>0 && <div className="missing"><span><AlertTriangle size={15}/> Evidence still needed</span><p>{data.missing[0]}</p>{data.missing.length>1&&<button onClick={()=>onTab("Findings")}>View all evidence <ChevronRight size={14}/></button>}</div>}</>:<div className="panel-empty"><ShieldCheck size={30}/><p>No root cause hypothesis available.</p><span>Run an investigation to analyze correlated evidence.</span></div>}
  </article>;
}
function Timeline({ events }) {
  return <article className="panel"><header className="panel-header"><div><h2>Evidence timeline</h2><p>Correlated metrics, logs and deployments</p></div><span className="badge">{events.length} events</span></header>{events.length?<ol className="timeline-list">{events.map((e,i)=><li key={i}><span className={`event-node ${e.event_type??e.type}`}>{(e.event_type??e.type)==="deployment"?<GitCommitHorizontal size={15}/>:(e.event_type??e.type)==="log"?<TerminalSquare size={15}/>:<Activity size={15}/>}</span><div><div className="timeline-meta"><span>{e.event_type??e.type??"evidence"}{e.verified===false?" · reported":""}</span><time>{timestamp(e.timestamp)}</time></div><p>{e.description??e.observation}</p></div></li>)}</ol>:<div className="panel-empty"><Clock3 size={26}/><p>No events available.</p></div>}</article>;
}
function Runbooks({ initial = [], service }) {
  const [query,setQuery] = useState("");
  const [results,setResults] = useState(null);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState("");
  async function search(e){ e.preventDefault(); if(!query.trim())return; setBusy(true);setError("");try{const data=await searchRunbooks(service,query.trim());setResults(data.map(x=>({...x.document,relevance_score:x.relevance_score})));}catch(err){setError(err.message)}finally{setBusy(false)}}
  const items = results??initial;
  return <article className="panel runbooks"><header className="panel-header"><div className="panel-title"><span className="panel-icon"><BookOpen size={18}/></span><div><h2>Runbook evidence</h2><p>Read-only operational knowledge</p></div></div></header><form className="search-row" onSubmit={search}><Search size={17}/><input aria-label="Search runbooks" value={query} onChange={e=>setQuery(e.target.value)} placeholder="Search operational runbooks…"/><button className="small primary" disabled={busy||!query.trim()}>{busy?"Searching…":"Search"}</button></form>{error&&<p role="alert" className="error-text">{error}</p>}{items.length? <div className="runbook-grid">{items.map((r,i)=><section className="runbook-card" key={i}><div><h3>{r.section??"Runbook section"}</h3><span className="muted mini">{r.source??""}</span></div><div className="markdown"><ReactMarkdown remarkPlugins={[remarkGfm]}>{r.content}</ReactMarkdown></div></section>)}</div>:<div className="panel-empty"><BookOpen size={27}/><p>No runbook evidence yet. Search for guidance above.</p></div>}</article>;
}
function Findings({ data }) {
  return <article className="panel"><header className="panel-header"><div><h2>Investigation findings</h2><p>Recommendations and limitations</p></div></header>{data?<div className="findings"><h3><ShieldCheck size={17}/> Recommended next steps</h3><ol>{data.recommendations.map(s=><li key={s}>{s}</li>)}</ol><h3><AlertTriangle size={17}/> Missing evidence</h3><ul>{data.missing.map(s=><li key={s}>{s}</li>)}</ul>{!data.recommendations.length&&!data.missing.length&&<p>No additional findings reported.</p>}</div>:<div className="panel-empty">Run an investigation to see findings.</div>}</article>;
}
const AGENT_LABELS={traces:"Trace agent",metrics:"Metrics agent",logs:"Logs agent",deployments:"Deployment agent",runbooks:"Runbook agent",rca:"Root cause agent",verification:"Verification",llm_review:"LLM reviewer",remediation:"Diagnostic recommendations"};
function AgentWorkflow({data}){
  const workflow=data?.workflow;
  const refs=new Map((data?.evidenceCatalog??[]).map(e=>[e.id,e]));
  if(!workflow)return <article className="panel"><div className="panel-empty"><Layers size={28}/><p>No agent trace available.</p><span>Run a new investigation to see the supervisor's completed execution trace.</span></div></article>;
  return <div className="agent-workspace">
    <article className="panel">
      <header className="panel-header"><div><h2>Agent execution</h2><p>Completed investigation trace · independent collection runs in parallel</p></div><span className="badge">{number(workflow.elapsed_ms,"ms")}</span></header>
      <div className="agent-trace-list">{(workflow.agents??[]).map((agent,i)=><div className="agent-trace-row" key={i}><div><strong>{AGENT_LABELS[agent.agent]??agent.agent}</strong><p>{agent.detail}</p></div><div className="agent-trace-meta"><span className={"badge "+(agent.status==="completed"?"success":["failed","timeout"].includes(agent.status)?"danger":["partial","fallback","no_data"].includes(agent.status)?"warning":"")}>{agent.status.replaceAll("_"," ")}</span><small>{number(agent.elapsed_ms,"ms")}</small></div></div>)}</div>
      {workflow.review&&<p className="agent-review-note">Validated reviewer: {workflow.review.model} · {workflow.review.provider}</p>}
    </article>
    <article className="panel"><header className="panel-header"><div><h2>Competing hypotheses</h2><p>Evidence-supported ranking, not confirmed causes</p></div></header>
      {data.hypotheses.length?<div className="hypothesis-stack">{data.hypotheses.map((h,i)=><div className="agent-hypothesis" key={h.id??i}><div className="agent-hypothesis-title"><h3>{h.hypothesis}</h3><span className={"badge "+(h.status==="supported"?"success":h.status==="contradicted"?"danger":"warning")}>{h.status??"unverified"}</span></div><p className="score-note">Evidence score {typeof h.confidence?.score==="number"?h.confidence.score.toFixed(2):"—"} · heuristic</p>
      {(h.support_ids??[]).length>0&&<details><summary>Supporting evidence ({h.support_ids.length})</summary><ul>{h.support_ids.map(id=><li key={id}><code>{id}</code> {refs.get(id)?.observation??"Evidence unavailable"}</li>)}</ul></details>}
      {(h.contradiction_ids??[]).length>0&&<details><summary>Contradicting evidence ({h.contradiction_ids.length})</summary><ul>{h.contradiction_ids.map(id=><li key={id}><code>{id}</code> {refs.get(id)?.observation??"Evidence unavailable"}</li>)}</ul></details>}
      </div>)}</div>:<div className="panel-empty">No supported root cause hypothesis.</div>}
    </article>
    <article className="panel"><header className="panel-header"><div><h2>Diagnostic proposals</h2><p>Read-only recommendations · no execution permissions</p></div></header><div className="agent-trace-list">{data.proposedActions.map(action=><div className="agent-trace-row" key={action.id}><div><strong>{action.description}</strong><p>Proposed only</p></div><span className={"badge "+(action.risk==="operator_review"?"warning":"")}>{action.risk==="operator_review"?"Operator review":"Read-only"}</span></div>)}</div></article>
  </div>;
}

function DiagnosticReviews({data,principal}){
  const [token,setToken]=useState(""),[reason,setReason]=useState(""),[records,setRecords]=useState({}),[current,setCurrent]=useState(""),[message,setMessage]=useState(""),[pending,setPending]=useState(false),[loaded,setLoaded]=useState(false);
  const actions=data?.proposedActions?.filter(a=>a.risk==="operator_review"&&a.execution_enabled===false)??[];
  const selected=actions.find(a=>a.id===current);
  async function load(){setPending(true);setMessage("");try{const result=await getDiagnosticReviews(data.id,token);setRecords(Object.fromEntries(result.reviews.map(r=>[r.action_id,r])));setLoaded(true);setMessage("Review records loaded.")}catch(e){setLoaded(false);setMessage(e.message)}finally{setPending(false)}}
  async function decide(decision){if(!selected||!reason.trim())return;setPending(true);setMessage("");try{const record=await submitDiagnosticReview(data.id,selected.id,decision,reason.trim(),token);setRecords(old=>({...old,[record.action_id]:record}));setReason("");setMessage("Decision recorded. No command was executed.")}catch(e){setMessage(e.message)}finally{setPending(false)}}
  if(principal&&principal.role!=="operator")return <article className="panel"><div className="panel-empty">Operator access required for diagnostic reviews.</div></article>;
  if(!data?.id||!actions.length)return <article className="panel"><div className="panel-empty">No persisted diagnostic requiring operator review.</div></article>;
  return <article className="panel review-panel"><header className="panel-header"><div><h2>Operator review</h2><p>Record a decision about a diagnostic proposal only. Approval does not execute it.</p></div></header>
    {!principal&&<label className="review-field">Local review token<input type="password" autoComplete="off" value={token} onChange={e=>{setToken(e.target.value);setLoaded(false);setRecords({});setCurrent("");setReason("");setMessage("")}} placeholder="Server-configured token"/></label>}
    <button className="secondary" disabled={pending||(!principal&&!token)} onClick={load}>Load review records</button>
    {loaded&&<div className="review-actions">{actions.map(action=><div className="agent-trace-row" key={action.id}><div><strong>{action.description}</strong><p>{records[action.id]?"Recorded: "+records[action.id].decision+" — "+records[action.id].reason:"Awaiting operator review"}</p></div>{records[action.id]?<span className="badge">{records[action.id].decision}</span>:<button className="secondary" disabled={pending} onClick={()=>{setCurrent(action.id);setReason("")}}>Review</button>}</div>)}
    {selected&&!records[current]&&<div className="review-form"><label className="review-field">Reason for decision<textarea value={reason} onChange={e=>setReason(e.target.value)} maxLength={500} placeholder="Explain your decision"/></label><div className="heading-actions"><button className="secondary" disabled={pending||!reason.trim()} onClick={()=>decide("rejected")}>Reject proposal</button><button className="primary" disabled={pending||!reason.trim()} onClick={()=>decide("approved")}>Approve proposal</button></div></div>}</div>}
    {message&&<p role="status" className="agent-review-note">{message}</p>}
  </article>;
}
function LiveAgentProgress({rows}){
  return <article className="panel"><header className="panel-header"><div><h2>Agent progress</h2><p>Current server-reported status · refreshed during incident polling</p></div></header>
    <div className="agent-trace-list">{rows.map(a=><div key={a.agent} className="agent-trace-row"><div><strong>{AGENT_LABELS[a.agent]??a.agent}</strong><p>{a.detail}</p></div><span className={"badge "+(a.status==="completed"?"success":["failed","timeout"].includes(a.status)?"danger":"warning")}>{a.status.replaceAll("_"," ")}</span></div>)}</div>
  </article>;
}
function TraceContext({data}){
  const traces=data?.traces??[];
  return <article className="panel"><header className="panel-header"><div><h2>Trace summaries</h2><p>Slow-request and general Tempo samples · ingestion can lag; summaries are not proof of root cause</p></div><span className="badge">{traces.length} traces</span></header>
    {traces.length?<div className="table-scroll"><table><thead><tr><th>Operation</th><th>Time</th><th>Duration</th><th>Trace ID</th></tr></thead><tbody>{traces.map(t=><tr key={t.trace_id}><td>{t.operation}</td><td>{timestamp(t.timestamp)}</td><td>{number(t.duration_ms,"ms")}</td><td><code>{t.trace_id}</code></td></tr>)}</tbody></table></div>:<div className="panel-empty">No trace summaries returned for this investigation.</div>}
  </article>;
}

function JobAudit({id}){
  const [events,setEvents]=useState([]),[error,setError]=useState(""),[loading,setLoading]=useState(false);
  async function load(){setLoading(true);setError("");try{setEvents((await getJobAudit(id)).events)}catch(e){setError(e.message)}finally{setLoading(false)}}
  return <article className="panel"><header className="panel-header"><div><h2>Investigation lifecycle</h2><p>Persisted job transitions and named actors</p></div><button className="secondary" disabled={!id||loading} onClick={load}>Load audit records</button></header>{error&&<p role="alert">{error}</p>}{events.map((e,i)=><div className="agent-trace-row" key={i}><strong>{e.event.replaceAll("_"," ")}</strong><span>{e.actor} · attempt {e.attempt} · {timestamp(e.created_at)}</span></div>)}</article>;
}
const tabs = ["Overview","Timeline","Logs","Runbooks","Findings","Agents","Traces","Reviews","Audit"];
export default function Dashboard({ data, telemetry, service, status, busy, error, onNew, onDemo, onLab, principal, onCancel, tab, setTab, onRefresh }) {
  const latest = telemetry?.metrics?.at(-1)??{};
  const obs = data?.chart??telemetry?.metrics??[];
  const cards = data?.metrics??METRICS.map(m=>({...m,current:latest[m.key]??null}));
  const degraded=!!data?.anomalies.length && !data?.reportOnly;
  return <>
    <div className="page-heading"><div><div className="breadcrumb"><span>Workspace</span><ChevronRight size={13}/><span>Overview</span></div><h1>Incident command center</h1><p>Correlate operational signals and investigate service failures.</p></div><div className="heading-actions">{onLab&&<button className="secondary" onClick={onLab} disabled={busy}><Activity size={16}/> Investigate live lab</button>}<button className="secondary" onClick={onRefresh} disabled={busy}><Activity size={16}/> Refresh</button><button className="primary" onClick={onNew} disabled={busy||principal?.role==="viewer"}><FileText size={17}/> New incident</button></div></div>
    <div className="service-strip"><div><div className="service-symbol"><Layers size={20}/></div><div><strong>{service}</strong><span><span className="small-dot"/> {data?.reportOnly?"Report only · unverified":(data?.telemetrySource??telemetry?.source)==="runtime_lab"?(data||telemetry?.metrics?.length?"Measured isolated-lab telemetry":"Lab telemetry unavailable"):telemetry?.metrics?.length?"Local / simulated telemetry":"No independent telemetry available"}</span></div></div><div className="status-set">{onCancel&&status?.incident_id&&["CREATED","INVESTIGATING"].includes(status.status)&&<button className="secondary small" onClick={onCancel}>Cancel investigation</button>}{status?.job&&<span className="badge">Attempt {status.job.attempt}</span>}{data?.window.start&&<span className="badge"><CalendarClock size={14}/>{timestamp(data.window.start)} – {timestamp(data.window.end)}</span>}<span className={`badge ${degraded?"danger":busy||data?.reportOnly?"warning":data?"success":""}`}><CircleDot size={13}/>{busy?status?.stage?.replaceAll("_"," ").toLowerCase()||"investigating":data?.reportOnly?"Unverified report analysis":degraded?"Service degradation detected":data?"Investigation complete":status?.status==="CANCELLED"?"Investigation cancelled":"Ready to investigate"}</span></div></div>
    {error&&<div className="error-banner" role="alert"><AlertTriangle size={18}/><span>{error}</span></div>}
    {busy&&<div className="progress-banner" role="status"><span className="spinner"/><div><strong>Investigation in progress</strong><p>{status?.stage?.replaceAll("_"," ")||"Submitting incident…"}</p></div></div>}
    {!data&&!busy&&<div className="intro-banner"><div><h2>Start an investigation</h2><p>Upload a report or investigate the selected service. Metrics appear when available for the selected service.</p></div><button className="secondary" onClick={onDemo} disabled={principal?.role==="viewer"}>Run demo investigation <ArrowUpRight size={15}/></button></div>}
    <div className="metrics-grid">{cards.map(m=><MetricCard key={m.key} metric={m} observations={obs}/>)}</div>
    {data?.reportOnly&&<div className="intro-banner"><div><h2>Independent telemetry unavailable</h2><p>Findings are based on supplied incident context, not confirmed production measurements. Connect telemetry to verify them.</p></div></div>}<nav className="tabs" aria-label="Investigation views">{tabs.filter(t=>t!=="Traces"||data?.telemetrySource==="runtime_lab"||telemetry?.source==="runtime_lab").map(t=><button key={t} className={tab===t?"selected":""} onClick={()=>setTab(t)} aria-current={tab===t?"page":undefined}>{t}{t==="Timeline"&&data?.timeline.length>0&&<span>{data.timeline.length}</span>}</button>)}</nav>
    {tab==="Overview"&&<><div className="overview-grid"><article className="panel chart-panel"><header className="panel-header"><div className="panel-title"><span className="panel-icon"><TrendingUp size={18}/></span><div><h2>Latency progression</h2><p>API and database response times</p></div></div></header><LatencyChart observations={obs} deployment={data?.deployment} window={data?.window}/></article><Hypothesis data={data} onTab={setTab}/></div>{data&&<div className="overview-bottom"><Timeline events={data.timeline.slice(0,5)}/><Findings data={data}/></div>}</>}
    {tab==="Timeline"&&<Timeline events={data?.timeline??[]}/>}
    {tab==="Logs"&&<article className="panel"><header className="panel-header"><div><h2>Application logs</h2><p>Events collected during this investigation</p></div><span className="badge">{data?.logs.length??0} entries</span></header><div className="log-list">{data?.logs.length?data.logs.map((log,i)=><pre key={i}>{typeof log==="string"?log:JSON.stringify(log)}</pre>):<div className="panel-empty"><TerminalSquare size={28}/><p>No investigation logs yet.</p></div>}</div></article>}
    {tab==="Runbooks"&&<Runbooks key={service+":"+(data?.id??"none")} initial={data?.runbooks??[]} service={service}/>}
    {tab==="Findings"&&<Findings data={data}/>}
    {tab==="Agents"&&(busy&&status?.agent_progress?.length?<LiveAgentProgress rows={status.agent_progress}/>:<AgentWorkflow data={data}/>)}
    {busy&&tab!=="Agents"&&status?.agent_progress?.length>0&&<LiveAgentProgress rows={status.agent_progress}/>}
    {tab==="Traces"&&<TraceContext data={data}/>}
    {tab==="Reviews"&&<DiagnosticReviews key={data?.id??"none"} data={data} principal={principal}/>}
    {tab==="Audit"&&<JobAudit key={data?.id??status?.incident_id??"none"} id={data?.id??status?.incident_id}/>}

    <footer className="dashboard-footer"><span>Read-only investigation · verify hypotheses before production changes</span><span>{data?.id?"Incident "+data.id.slice(0,8):"No incident selected"}</span></footer>
  </>;
}
