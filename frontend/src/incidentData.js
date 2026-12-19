export const SERVICE = "payment-api";
export const DEMO_WINDOW = { start_time: "2026-10-19T14:35:00Z", end_time: "2026-10-19T14:55:00Z" };
export const METRICS = [
  { key: "p95_ms", title: "API p95 latency", unit: "ms", icon: "latency" },
  { key: "p99_ms", title: "API p99 latency", unit: "ms", icon: "latency" },
  { key: "database_latency_ms", title: "Database latency", unit: "ms", icon: "database" },
  { key: "error_rate_percent", title: "Error rate", unit: "%", icon: "error" },
  { key: "cpu_percent", title: "CPU utilization", unit: "%", icon: "cpu" },
  { key: "memory_percent", title: "Memory utilization", unit: "%", icon: "memory" },
];
export function timestamp(value) {
  if (!value) return "—";
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? value : d.toISOString().slice(11, 19) + " UTC";
}
export function number(value, unit = "") {
  return typeof value === "number" && Number.isFinite(value) ? value.toLocaleString("en-US", { maximumFractionDigits: 2 }) + (unit === "%" ? "%" : unit ? " " + unit : "") : "—";
}
function rangeMatch(p, start, end) {
  return (!start || Date.parse(p.timestamp) >= Date.parse(start)) && (!end || Date.parse(p.timestamp) <= Date.parse(end));
}
export function normalizeIncident(raw, telemetry, meta = {}) {
  if (!raw) return null;
  const pack = raw.report ?? raw;
  const report = pack.final_report ?? pack;
  const summary = pack.investigation_summary ?? {};
  const evidence = report.observed_evidence ?? {};
  const rca = pack.rca_analysis ?? {};
  const hypotheses = report.root_cause_hypotheses ?? rca.hypotheses ?? [];
  const window = pack.investigation_window ?? report.investigation_window ?? {};
  const start = window.start ?? raw.start_time ?? null, end = window.end ?? raw.end_time ?? null;
  const service = raw.service ?? pack.service ?? report.affected_service ?? meta.service ?? SERVICE;
  const reportOnly = (pack.analysis_mode ?? report.analysis_mode) === "report_only";
  const data = !reportOnly && telemetry?.service===service ? telemetry.metrics ?? [] : [];
  const packMetrics = pack.metrics?.metrics;
  const packBaseline = pack.baseline_metrics?.metrics;
  const observations = Array.isArray(packMetrics) ? packMetrics : data.filter(p => rangeMatch(p, start, end));
  const previous = data.filter(p => start && Date.parse(p.timestamp) < Date.parse(start));
  const baseline = Array.isArray(packBaseline) ? packBaseline :
    (start ? previous.filter(p => !end || Date.parse(p.timestamp) >= Date.parse(start) - (Date.parse(end) - Date.parse(start))) : observations.slice(0, 4));
  const latest = observations.at(-1) ?? {};
  const anomalies = evidence.anomalies ?? summary.observed_anomalies ?? [];
  const supporting = evidence.supporting_evidence ?? [];
  const chart = [...new Map([...baseline, ...observations].map(p => [p.timestamp, p])).values()].sort((a,b) => Date.parse(a.timestamp) - Date.parse(b.timestamp));
  const runbooks = (report.runbook_guidance ?? pack.runbook_context ?? rca.runbook_guidance ?? []).flatMap(x => x.results ?? [x]).map(x => ({ ...(x.document ?? x), relevance_score: x.relevance_score })).filter(x => x.content);
  return {
    id: raw.incident_id ?? pack.incident_id ?? meta.id,
    service, reportOnly, telemetrySource: report.telemetry_source ?? pack.telemetry_source ?? telemetry?.source ?? "local_fixture", traces: report.traces ?? pack.traces ?? [],
    status: raw.status ?? "COMPLETED",
    description: typeof report.incident === "string" ? report.incident : meta.description ?? raw.description ?? "Incident investigation",
    window: { start, end },
    metrics: METRICS.map(m => {
      const official = reportOnly ? (report.reported_metrics?.[m.key] ?? pack.metric_analysis?.metrics?.[m.key]) : pack.metric_analysis?.metrics?.[m.key]; const anomaly = anomalies.find(x => x.metric === m.key);
      const supportingMetric = supporting.find(x => x.observation?.startsWith(m.key + ":"));
      // Use backend anomaly data when available, otherwise display actual observed raw values.
      const baselineValue = baseline.map(p => p[m.key]).filter(Number.isFinite);
      const avg = baselineValue.length ? baselineValue.reduce((a,b) => a+b,0)/baselineValue.length : null;
      const current = official?.current ?? anomaly?.current ?? latest[m.key] ?? null;
      const base = official && Object.hasOwn(official,"baseline") ? official.baseline : anomaly?.baseline ?? (supportingMetric && Number(supportingMetric.observation.match(/baseline=([\d.]+)/)?.[1])) ?? avg;
      const change = official && Object.hasOwn(official,"change_percent") ? official.change_percent : anomaly?.change_percent ?? (base && current != null ? (current-base)/base*100 : null);
      return { ...m, current, baseline: Number.isFinite(base) ? base : null, change, reported: reportOnly && current!=null, anomaly: official?.anomaly ?? !!anomaly };
    }),
    chart, reportedContext: report.reported_incident_context ?? pack.reported_incident_context, deployment: pack.deployment ?? evidence.deployment ?? null,
    timeline: report.timeline ?? pack.timeline ?? [],
    logs: pack.logs ?? evidence.key_logs ?? summary.key_logs ?? [],
    workflow: report.agent_workflow ?? pack.agent_workflow ?? null,
    evidenceCatalog: report.evidence_catalog ?? pack.evidence_catalog ?? [],
    proposedActions: report.proposed_actions ?? pack.proposed_actions ?? [],
    anomalies, hypotheses, missing: report.missing_evidence ?? rca.missing_evidence ?? hypotheses[0]?.confidence?.limitations ?? [],
    runbooks, recommendations: report.recommended_next_steps ?? rca.recommendations ?? [],
  };
}
export function contextFor(data) {
  if (!data) return {};
  return { incident_id: data.id, service: data.service, incident: data.description, investigation_window: data.window, hypothesis: data.hypotheses[0], alternative_hypotheses: data.hypotheses.slice(1,4).map(({hypothesis,status,confidence,diagnostic_ids})=>({hypothesis,status,confidence,diagnostic_ids})), anomalies: data.anomalies, key_logs: data.logs.slice(0, 10), deployment: data.deployment, missing_evidence: data.missing, recommendations: data.recommendations, runbook_guidance: data.runbooks.slice(0, 3), reported_metrics: data.metrics.filter(m=>m.reported).map(m=>({metric:m.key,current:m.current,baseline:m.baseline,verified:false})), evidence_source: data.reportOnly ? "Supplied report/description only; unverified, no independent telemetry." : data.telemetrySource === "runtime_lab" ? "Measured telemetry from the isolated laboratory (not production); trace summaries are contextual." : "Local/simulated telemetry; not live production monitoring." };
}
export function parseToolOutput(response) {
  if (response.structured_content) return response.structured_content.result ?? response.structured_content;
  const items = (response.content ?? []).filter(x => x.type === "text").map(x => { try { return JSON.parse(x.text); } catch { return x.text; } });
  return items.length === 1 ? items[0] : items;
}
