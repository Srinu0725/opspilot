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
const tabs = ["Overview","Timeline","Logs","Runbooks","Findings"];
export default function Dashboard({ data, telemetry, service, status, busy, error, onNew, onDemo, tab, setTab, onRefresh }) {
  const latest = telemetry?.metrics?.at(-1)??{};
  const obs = data?.chart??telemetry?.metrics??[];
  const cards = data?.metrics??METRICS.map(m=>({...m,current:latest[m.key]??null}));
  const degraded=!!data?.anomalies.length && !data?.reportOnly;
  return <>
    <div className="page-heading"><div><div className="breadcrumb"><span>Workspace</span><ChevronRight size={13}/><span>Overview</span></div><h1>Incident command center</h1><p>Correlate operational signals and investigate service failures.</p></div><div className="heading-actions"><button className="secondary" onClick={onRefresh} disabled={busy}><Activity size={16}/> Refresh</button><button className="primary" onClick={onNew} disabled={busy}><FileText size={17}/> New incident</button></div></div>
    <div className="service-strip"><div><div className="service-symbol"><Layers size={20}/></div><div><strong>{service}</strong><span><span className="small-dot"/> {data?.reportOnly?"Report only · unverified":telemetry?.metrics?.length?"Local / simulated telemetry":"No independent telemetry available"}</span></div></div><div className="status-set">{data?.window.start&&<span className="badge"><CalendarClock size={14}/>{timestamp(data.window.start)} – {timestamp(data.window.end)}</span>}<span className={`badge ${degraded?"danger":busy||data?.reportOnly?"warning":data?"success":""}`}><CircleDot size={13}/>{busy?status?.stage?.replaceAll("_"," ").toLowerCase()||"investigating":data?.reportOnly?"Unverified report analysis":degraded?"Service degradation detected":data?"Investigation complete":"Ready to investigate"}</span></div></div>
    {error&&<div className="error-banner" role="alert"><AlertTriangle size={18}/><span>{error}</span></div>}
    {busy&&<div className="progress-banner" role="status"><span className="spinner"/><div><strong>Investigation in progress</strong><p>{status?.stage?.replaceAll("_"," ")||"Submitting incident…"}</p></div></div>}
    {!data&&!busy&&<div className="intro-banner"><div><h2>Start an investigation</h2><p>Upload a report or investigate the selected service. Metrics appear when available for the selected service.</p></div><button className="secondary" onClick={onDemo}>Run demo investigation <ArrowUpRight size={15}/></button></div>}
    <div className="metrics-grid">{cards.map(m=><MetricCard key={m.key} metric={m} observations={obs}/>)}</div>
    {data?.reportOnly&&<div className="intro-banner"><div><h2>Independent telemetry unavailable</h2><p>Findings are based on supplied incident context, not confirmed production measurements. Connect telemetry to verify them.</p></div></div>}<nav className="tabs" aria-label="Investigation views">{tabs.map(t=><button key={t} className={tab===t?"selected":""} onClick={()=>setTab(t)} aria-current={tab===t?"page":undefined}>{t}{t==="Timeline"&&data?.timeline.length>0&&<span>{data.timeline.length}</span>}</button>)}</nav>
    {tab==="Overview"&&<><div className="overview-grid"><article className="panel chart-panel"><header className="panel-header"><div className="panel-title"><span className="panel-icon"><TrendingUp size={18}/></span><div><h2>Latency progression</h2><p>API and database response times</p></div></div></header><LatencyChart observations={obs} deployment={data?.deployment} window={data?.window}/></article><Hypothesis data={data} onTab={setTab}/></div>{data&&<div className="overview-bottom"><Timeline events={data.timeline.slice(0,5)}/><Findings data={data}/></div>}</>}
    {tab==="Timeline"&&<Timeline events={data?.timeline??[]}/>}
    {tab==="Logs"&&<article className="panel"><header className="panel-header"><div><h2>Application logs</h2><p>Events collected during this investigation</p></div><span className="badge">{data?.logs.length??0} entries</span></header><div className="log-list">{data?.logs.length?data.logs.map((log,i)=><pre key={i}>{typeof log==="string"?log:JSON.stringify(log)}</pre>):<div className="panel-empty"><TerminalSquare size={28}/><p>No investigation logs yet.</p></div>}</div></article>}
    {tab==="Runbooks"&&<Runbooks key={service+":"+(data?.id??"none")} initial={data?.runbooks??[]} service={service}/>}
    {tab==="Findings"&&<Findings data={data}/>}
    <footer className="dashboard-footer"><span>Read-only investigation · verify hypotheses before production changes</span><span>{data?.id?"Incident "+data.id.slice(0,8):"No incident selected"}</span></footer>
  </>;
}
