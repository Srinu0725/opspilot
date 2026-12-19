"""Service-scoped read-only tool agents. No LLM is needed for evidence collection."""
import math
from datetime import timedelta, timezone

from app.investigation_agents.investigation_state import AgentOutput, InvestigationState
from app.observability.time_utils import parse_timestamp


def utc(value):
    parsed = parse_timestamp(value)
    if parsed is None:
        return None
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)


def _metric_data(value, service):
    if not isinstance(value, dict) or value.get("error") or value.get("service", service) != service:
        return {"service": service, "metrics": []}
    rows = value.get("metrics", [])
    if not isinstance(rows, list):
        raise ValueError("Invalid metrics")
    out = []
    for row in rows:
        if not isinstance(row, dict) or not utc(row.get("timestamp")):
            continue
        clean = {k: v for k, v in row.items()
                 if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)}
        clean["timestamp"] = utc(row["timestamp"]).isoformat()
        out.append(clean)
    return {"service": service, "metrics": sorted(out, key=lambda row: row["timestamp"])}


class MetricsAgent:
    name = "metrics"

    def __init__(self, provider, analyzer, baseline):
        self.provider, self.analyzer, self.baseline = provider, analyzer, baseline

    def run(self, state: InvestigationState) -> AgentOutput:
        service, start, end = state.service, state.start_time, state.end_time
        metrics = _metric_data(self.provider.get_service_metrics(service=service, start_time=start, end_time=end), service)
        start_dt, end_dt = utc(start), utc(end)
        metrics["metrics"] = [r for r in metrics["metrics"] if
                             (start_dt is None or utc(r["timestamp"]) >= start_dt) and
                             (end_dt is None or utc(r["timestamp"]) <= end_dt)]
        if not metrics["metrics"]:
            return AgentOutput({"metrics": metrics, "baseline": {"service": service, "metrics": []},
                                "analysis": {"service": service, "metrics": {}, "status": "no_data"}}, "no_data", "No metric samples in the requested window.")
        baseline = {"service": service, "metrics": []}
        if start_dt:
            try:
                baseline = _metric_data(self.baseline(service=service, start_time=start, end_time=end), service)
                baseline["metrics"] = [r for r in baseline["metrics"] if utc(r["timestamp"]) < start_dt]
            except Exception:
                # Preserve independently collected current metrics if the baseline source failed.
                pass
        analysis = self.analyzer.analyze(metrics_data=metrics, baseline_data=baseline)
        # Do not call incident samples an independent baseline. Without explicit
        # window bounds the legacy first-sample comparison is labeled as such.
        sufficient = bool(baseline["metrics"]) if start_dt else len(metrics["metrics"]) > self.analyzer.baseline_points
        analysis["baseline_source"] = "historical" if baseline["metrics"] else ("early_samples" if sufficient else "unavailable")
        for result in analysis.get("metrics", {}).values():
            if not sufficient:
                result.update(baseline=None, change_percent=None, anomaly=False)
            elif not math.isfinite(result["change_percent"]):
                result["change_percent"] = None
        if not sufficient:
            analysis["status"] = "insufficient_baseline"
        count = len(metrics["metrics"])
        return AgentOutput({"metrics": metrics, "baseline": baseline, "analysis": analysis},
                           "completed" if sufficient else "partial",
                           f"{count} samples; baseline: {analysis['baseline_source']}.", count)


class LogsAgent:
    name = "logs"

    def __init__(self, provider):
        self.provider = provider

    def run(self, state: InvestigationState) -> AgentOutput:
        logs = self.provider.search_logs(service=state.service, start_time=state.start_time, end_time=state.end_time)
        if not isinstance(logs, list):
            raise ValueError("Invalid logs")
        start, end = utc(state.start_time), utc(state.end_time)
        filtered = []
        for line in logs:
            if not isinstance(line, str) or not line.strip() or line.startswith("No logs available for service:"):
                continue
            ts = utc(line.split(" ", 1)[0])
            if (start or end) and ts is None:
                continue
            if ts and ((start and ts < start) or (end and ts > end)):
                continue
            filtered.append(line)
        return AgentOutput(filtered, "completed" if filtered else "no_data", f"{len(filtered)} independent log events.", len(filtered))


class DeploymentAgent:
    name = "deployments"

    def __init__(self, provider):
        self.provider = provider

    def run(self, state: InvestigationState) -> AgentOutput:
        value = self.provider.get_recent_deployment(service=state.service)
        if not isinstance(value, dict) or value.get("error") or not value or value.get("service", state.service) != state.service:
            return AgentOutput(None, "no_data", "No matching deployment record.")
        deployed = utc(value.get("deployed_at"))
        start, end = utc(state.start_time), utc(state.end_time)
        if deployed is None or (end and deployed > end) or (start and deployed < start-timedelta(hours=24)):
            return AgentOutput(None, "no_data", "Deployment missing a timestamp or outside the investigation lookback.")
        return AgentOutput(value, "completed", "Deployment record collected; chronology must be verified.", 1)


class TraceAgent:
    """Contextual trace search; summaries alone cannot prove span-level causation."""
    name = "traces"

    def __init__(self, provider):
        self.provider=provider

    def run(self,state):
        traces=self.provider.search_traces(state.service,state.start_time,state.end_time)
        if not isinstance(traces,list):
            raise ValueError("Invalid traces")
        return AgentOutput(traces,"completed" if traces else "no_data",
                           f"{len(traces)} time-scoped laboratory trace summaries.",len(traces))
