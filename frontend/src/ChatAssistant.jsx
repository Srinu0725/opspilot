import { useEffect, useRef, useState } from "react";
import { ArrowUp, X, Maximize2, Minimize2, MessageCircle, Sparkles, Square, RotateCcw, Database, BookOpen, Activity, ChevronDown } from "lucide-react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { callMcpTool, streamChatWithOpsPilot, getServiceMetrics, searchRunbooks } from "./api";
import { contextFor, normalizeIncident, number, parseToolOutput } from "./incidentData";
import "./ChatAssistant.css";

function summary(data) {
  if (!data) return "No incident is selected. Start an investigation on the dashboard or use **Investigate service** below.";
  const hypothesis = data.hypotheses[0];
  const provenance = data.reportOnly?"Reported context only (unverified). ":"";
  const anomalies = data.metrics.filter(m=>m.anomaly).map(m=>`- **${m.title}:** ${number(m.current,m.unit)} (baseline ${number(m.baseline,m.unit)})`).join("\n");
  return `### ${data.service} · Investigation summary\n${provenance+data.description}\n\n${anomalies || "No independently confirmed metric anomalies were returned."}\n\n**${data.reportOnly?"Reported signals":"Likely cause"}:** ${hypothesis?.hypothesis ?? "No supported hypothesis yet."}\n\n${hypothesis?.confidence?.score!=null?`**Evidence score:** ${hypothesis.confidence.score.toFixed(2)} (heuristic, not probability).\n\n`:""}**Next steps**\n${data.recommendations.map(s=>"- "+s).join("\n") || "- Collect additional evidence before drawing conclusions."}`;
}
export default function ChatAssistant({ data, telemetry, service, open, setOpen }) {
  const [expanded,setExpanded] = useState(false),[messages,setMessages] = useState([]),[prompt,setPrompt] = useState(""),[busy,setBusy] = useState(false),[elapsed,setElapsed] = useState(0),[error,setError] = useState(""),[lastQuestion,setLastQuestion] = useState(""),[lastTool,setLastTool]=useState(null),[toolContext,setToolContext]=useState(null);
  const ctrl = useRef(null),scrollRef=useRef(null),inputRef=useRef(null),timerRef=useRef(null);
  const [streamPhase,setStreamPhase]=useState("waiting");
  const messageSeq=useRef(0),lastHistory=useRef([]),lastReply=useRef(null);
  useEffect(()=>{if(open){scrollRef.current?.scrollTo({top:scrollRef.current.scrollHeight,behavior:"instant"});inputRef.current?.focus()}},[open]);
  useEffect(()=>{if(open)scrollRef.current?.scrollTo({top:scrollRef.current.scrollHeight,behavior:"instant"})},[messages,busy,open]);
  useEffect(()=>()=>{ctrl.current?.abort();clearInterval(timerRef.current)},[]);
  function add(text,role="assistant"){setMessages(old=>[...old,{role,text}])}
  function close(){setOpen(false);setExpanded(false)}
  async function send(question=prompt, forcedTool=null, retry=false){
    question=question.trim();
    if(!question||busy||ctrl.current)return;
    const history=retry?lastHistory.current:messages.filter(m=>!m.status||m.status==="complete").slice(-10).map(m=>({role:m.role,text:m.text}));
    if(retry&&lastReply.current!=null){
      const replaceId=lastReply.current;
      setMessages(old=>old.filter(m=>m.id!==replaceId||m.status==="complete"));
    }
    lastReply.current=null;
    lastHistory.current=history;
    if(!retry)add(question,"user");
    setPrompt("");setError("");setLastQuestion(question);setLastTool(forcedTool);
    const lower=question.toLowerCase();
    if(!forcedTool&&/^(hi|hello|hey|what can you do\??|what do you do\??)$/i.test(question)){
      add("I can investigate service degradation using metrics, logs, deployment events and runbooks; summarize the current incident; and identify the evidence still needed to validate root cause. Choose a quick action or ask a follow-up.");return;
    }
    if(!forcedTool&&/(summari[sz]e|summary|issues you found|what did you find)/i.test(lower)){
      add(summary(data??toolContext?.data));return;
    }
    const current=data??(toolContext?.service===service?toolContext.data:null);
    if(!forcedTool&&current&&/^(what (additional )?evidence (is (still )?missing|do (we|i) need)|show (missing|additional) evidence)\??$/i.test(question)){
      add("### Evidence still needed\n"+(current.missing.map(s=>"- "+s).join("\n")||"No additional evidence gaps were returned. The hypothesis still needs verification."));return;
    }
    if(!forcedTool&&current&&/^(what (are the )?next steps|what should (i|we) do next|show recommendations)\??$/i.test(question)){
      add("### Recommended next steps\n"+(current.recommendations.map(s=>"- "+s).join("\n")||"- Collect additional evidence."));return;
    }
    let tool=forcedTool;
    if(!tool&&/^(investigate|run an investigation|analyze incident)/i.test(lower))tool="investigate_service";
    if(!tool&&/^(show|inspect|get|retrieve).*(metrics)/i.test(lower))tool="get_metrics";
    if(!tool&&/^(find|search).*(runbook|guidance)/i.test(lower))tool="find_runbook_guidance";
    setLastTool(tool);setStreamPhase("waiting");
    const controller=new AbortController();ctrl.current=controller;setBusy(true);setElapsed(0);const started=Date.now();timerRef.current=setInterval(()=>setElapsed(Math.floor((Date.now()-started)/1000)),1000);
    let replyId=null, answer="", selectedProvider=null;
    try{
      if(tool){
        const args=tool==="find_runbook_guidance"?{service,query:question,top_k:3}:{service};
        const result=tool==="get_metrics"?await getServiceMetrics(service,controller.signal):tool==="find_runbook_guidance"?await searchRunbooks(service,question,controller.signal):parseToolOutput(await callMcpTool(tool,args,controller.signal));
        if(tool==="investigate_service"){
          const incident=normalizeIncident(result,telemetry,{service});
          setToolContext({data:incident,service});add(summary(incident));
        }else if(tool==="get_metrics"){
          const last=result?.metrics?.at(-1);
          add(last?`### Latest metrics · ${service}\n\n- **API p95:** ${number(last.p95_ms,"ms")}\n- **API p99:** ${number(last.p99_ms,"ms")}\n- **Database:** ${number(last.database_latency_ms,"ms")}\n- **CPU:** ${number(last.cpu_percent,"%")}\n- **Memory:** ${number(last.memory_percent,"%")}\n- **Error rate:** ${number(last.error_rate_percent,"%")}\n\nSource: ${result?.source==="runtime_lab"?"measured isolated-lab telemetry":"local demo telemetry"}.`:"No metrics returned by the tool.");
        }else{
          const arr=Array.isArray(result)?result:(result?.results??[]);
          add(arr.length?arr.map(item=>{const d=item.document??item;return `**${d.section??"Runbook"}**\n\n${d.content??String(item)}\n\n_Source: ${d.source??"runbook"}_`}).join("\n\n---\n\n"):"No relevant runbook sections returned.");
        }
      }else{
        const active=data??(toolContext?.service===service?toolContext.data:null);
        const result=await streamChatWithOpsPilot(question,history,{...contextFor(active),service},(event,payload)=>{
          if(controller.signal.aborted)return;
          if(event==="provider") selectedProvider=payload;
          if(event!=="delta")return;
          answer+=payload.text;
          const snapshot=answer;
          if(replyId==null){
            replyId=++messageSeq.current;
            const id=replyId;
            lastReply.current=id;
            setStreamPhase("receiving");
            setMessages(old=>[...old,{id,role:"assistant",text:snapshot,status:"streaming",meta:selectedProvider}]);
          }else{
            const id=replyId;
            setMessages(old=>old.map(m=>m.id===id?{...m,text:snapshot}:m));
          }
        },controller.signal);
        if(replyId==null)throw new Error("No response text returned.");
        const id=replyId;
        setMessages(old=>old.map(m=>m.id===id?{...m,status:"complete",meta:result}:m));
      }
    }catch(err){
      if(replyId!=null){
        const id=replyId;
        // Keep ordinary partial text visibly incomplete and out of subsequent history.
        // If the provider blocks output, remove the partial bubble instead.
        setMessages(old=>err.code==="blocked"?old.filter(m=>m.id!==id):old.map(m=>m.id===id?{...m,status:"interrupted"}:m));
      }
      setError(err.name==="AbortError"?"Request stopped. You can retry or use the available evidence.":err.message||"The assistant request failed.");
    }finally{clearInterval(timerRef.current);setBusy(false);ctrl.current=null}
  }
  const active=data??(toolContext?.service===service?toolContext.data:null);
  return <>
    {open&&<section className={`assistant-panel ${expanded?"expanded":""}`} aria-label="OpsPilot assistant">
      <header className="assistant-header"><div className="assistant-avatar"><Sparkles size={22}/></div><div><h2>OpsPilot Assistant</h2><p>{data?service+" · "+(data.id?.slice(0,8)??"incident"):service+" · No incident selected"}</p></div><div className="assistant-actions"><button className="icon-button" onClick={()=>setExpanded(v=>!v)} title={expanded?"Restore size":"Expand"} aria-label={expanded?"Restore size":"Expand assistant"}>{expanded?<Minimize2 size={18}/>:<Maximize2 size={18}/>}</button><button className="icon-button" aria-label="Minimize assistant" onClick={close}><X size={20}/></button></div></header>
      <div className="assistant-context"><CircleContext active={active}/><button aria-label="Clear conversation" onClick={()=>{ctrl.current?.abort();setMessages([]);setToolContext(null);setError("");lastHistory.current=[];lastReply.current=null}} disabled={busy}><RotateCcw size={14}/> Clear</button></div>
      <div className="assistant-messages" ref={scrollRef} aria-live="polite">
        {messages.length===0&&<div className="assistant-welcome"><div className="welcome-symbol"><Sparkles size={30}/></div><h3>How can I help investigate?</h3><p>Ask about the current incident or use an investigation tool.</p><div className="quick-actions"><button onClick={()=>send("Summarize the current incident")}><Activity size={16}/> Summarize incident</button><button onClick={()=>send("Investigate "+service,"investigate_service")}><Activity size={16}/> Investigate service</button><button onClick={()=>send("Show latest metrics","get_metrics")}><Database size={16}/> Inspect metrics</button><button onClick={()=>send("Find runbook guidance for latency","find_runbook_guidance")}><BookOpen size={16}/> Search runbooks</button></div></div>}
        {messages.map((msg,i)=><div key={i} className={`chat-message ${msg.role}`}>{msg.role==="assistant"&&<div className="message-mark"><Sparkles size={13}/></div>}<div className="chat-bubble markdown">{msg.status==="streaming"||msg.status==="interrupted"?<div className="stream-text">{msg.text}{msg.status==="streaming"&&<span className="stream-cursor" aria-hidden="true"/>}</div>:<ReactMarkdown remarkPlugins={[remarkGfm]} components={{a:({href,children})=><a href={href} target="_blank" rel="noreferrer">{children}</a>}}>{msg.text}</ReactMarkdown>}{msg.status==="interrupted"&&<div className="stream-meta incomplete">Incomplete response · excluded from follow-up context</div>}{msg.status==="complete"&&msg.meta&&<div className="stream-meta">{msg.meta.model} · {Number.isFinite(msg.meta.first_token_ms)?(msg.meta.first_token_ms/1000).toFixed(2)+"s to first text · ":""}{Number.isFinite(msg.meta.latency_ms)?(msg.meta.latency_ms/1000).toFixed(2)+"s total":""}{msg.meta.fallback_used?" · fallback":""}{["MAX_TOKENS","length"].includes(msg.meta.finish_reason)?" · output limit reached":""}</div>}</div></div>)}
        {busy&&<div className="assistant-pending" role="status"><span className="spinner"/><div>{lastTool?"Executing investigation tool":streamPhase==="receiving"?"Receiving response":"Waiting for first text"}<small>{elapsed}s elapsed{elapsed>15?" · You can stop waiting.":""}</small></div></div>}
        {error&&<div className="assistant-error" role="alert"><p>{error}</p><div><button onClick={()=>send(lastQuestion,lastTool,true)} disabled={busy}>Retry</button>{active&&<button onClick={()=>{add(summary(active));setError("")}}>Use available evidence</button>}</div></div>}
      </div>
      <form className="assistant-composer" onSubmit={e=>{e.preventDefault();send()}}><textarea ref={inputRef} value={prompt} onChange={e=>setPrompt(e.target.value)} onKeyDown={e=>{if(e.key==="Enter"&&!e.shiftKey){e.preventDefault();if(!busy)send()}}} placeholder="Ask about your incident…" rows={2} aria-label="Message OpsPilot"/>{busy?<button type="button" className="send-button stop-button" title="Stop waiting" aria-label="Stop request" onClick={()=>ctrl.current?.abort()}><Square size={17}/></button>:<button type="submit" className="send-button" disabled={!prompt.trim()} aria-label="Send message"><ArrowUp size={21}/></button>}</form>
      <div className="assistant-footer">Read-only guidance · Validate conclusions before acting</div>
    </section>}
    <button className="assistant-launcher" aria-expanded={open} aria-label={open?"Minimize OpsPilot assistant":"Open OpsPilot assistant"} title={open?"Minimize assistant":"Ask OpsPilot"} onClick={()=>open?close():setOpen(true)}>{open?<ChevronDown size={25}/>:<MessageCircle size={26}/>}</button>
  </>;
}
function CircleContext({active}){return <span className="assistant-context-text"><span className={`connection-dot ${active?"connected":""}`}/>{active?"Investigation context available":"General assistance"}</span>}
