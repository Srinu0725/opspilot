"""Evidence-linked competing hypotheses, deterministic verification and optional LLM review."""
import asyncio
import json
import os
from datetime import timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.investigation_agents.evidence_agents import utc
from app.investigation_agents.investigation_state import AgentOutput

# Diagnostic IDs are an allowlist. There is intentionally no execution function.
DIAGNOSTICS = {
    "query_plan": ("Compare read-only query plans and index usage with the previous release.", "operator_review"),
    "pool_metrics": ("Inspect pool utilization, wait time, checkout timeouts and connection limits.", "read_only"),
    "db_resources": ("Inspect database CPU, I/O, locks and slow-query statistics.", "read_only"),
    "cpu_profile": ("Inspect host/container CPU saturation, throttling and application profiles.", "read_only"),
    "memory_profile": ("Inspect memory trends, garbage collection and OOM events.", "read_only"),
    "dependency_health": ("Inspect downstream latency, errors and distributed traces.", "read_only"),
    "deploy_compare": ("Compare deployment changes with the onset of symptoms and previous version.", "read_only"),
    "collect_telemetry": ("Collect independent time-aligned metrics, logs and deployment records.", "read_only"),
}


def index_evidence(records):
    return [{"id": f"E{i+1:03}", **record} for i, record in enumerate(records)
            if record.get("evidence_type") in {"metric", "log", "deployment"}]


def _metric(rows, name, predicate):
    return [r["id"] for r in rows if r.get("evidence_type") == "metric"
            and (r.get("data") or {}).get("metric_name") == name
            and predicate(r.get("data") or {})]


def _logs(rows, signals):
    return [r["id"] for r in rows if r.get("evidence_type") == "log"
            and any(s in r.get("observation", "").lower() for s in signals)]


def _deployment_before_degradation(rows, analysis, observations, start):
    # A deployment must precede observed degradation; mere existence is not evidence.
    baseline = (analysis.get("metrics") or {}).get("database_latency_ms", {}).get("baseline")
    if not isinstance(baseline, (int, float)) or baseline <= 0:
        return []
    onset = next((utc(x["timestamp"]) for x in observations if
                  isinstance(x.get("database_latency_ms"), (int, float)) and x["database_latency_ms"] > 2*baseline), None)
    if onset is None:
        return []
    result = []
    for row in rows:
        if row["evidence_type"] != "deployment":
            continue
        data = row.get("data") or {}
        ts = utc(data.get("deployed_at"))
        if ts and onset-timedelta(hours=24) <= ts <= onset and any("query" in str(c).lower() or "database" in str(c).lower()
                                     for c in (data.get("changes") or [])):
            result.append(row["id"])
    return result


def _unique(values):
    return list(dict.fromkeys(values))


def build_hypotheses(evidence, analysis, observations, start=None):
    """Generate hypotheses from measured signals. Scores are transparent heuristics."""
    anomaly = lambda d: d.get("anomaly") is True
    normal = lambda d: d.get("anomaly") is False and d.get("baseline") is not None
    db = _metric(evidence, "database_latency_ms", anomaly)
    db_normal = _metric(evidence, "database_latency_ms", normal)
    api = _unique(_metric(evidence, "p95_ms", anomaly)+_metric(evidence, "p99_ms", anomaly))
    error = _metric(evidence, "error_rate_percent", anomaly)
    slow = _logs(evidence, ("slow query", "database query latency", "slow database query"))
    pool = _logs(evidence, ("pool exhausted", "pool exhaustion", "connection pool timeout", "connection checkout timeout", "pool is full"))
    dep = _deployment_before_degradation(evidence, analysis, observations, start)
    cpu = _metric(evidence, "cpu_percent", lambda d: d.get("current") is not None and d["current"] >= 85)
    cpu_low = _metric(evidence, "cpu_percent", lambda d: d.get("current") is not None and d["current"] < 70)
    mem = _metric(evidence, "memory_percent", lambda d: d.get("current") is not None and d["current"] >= 90)
    mem_low = _metric(evidence, "memory_percent", lambda d: d.get("current") is not None and d["current"] < 75)
    oom = _logs(evidence, ("out of memory", "oomkilled", "oom killed", "memory allocation failed"))
    downstream = _logs(evidence, ("upstream timeout", "downstream timeout", "upstream error", "dependency unavailable", "connection refused"))
    catalog = {row["id"]: row for row in evidence}
    candidates = []

    def add(id, label, groups, contradiction, checks, relevant, direct):
        if not relevant:
            return
        support = _unique([ref for group in groups if group for ref in group])
        counter = _unique(contradiction)
        modalities = {catalog[ref]["evidence_type"] for ref in support}
        # One vote per distinct predefined signal group, not per repeated log.
        group_count = sum(bool(g) for g in groups)
        score = min(.75, .25 * group_count)
        if not direct:
            score = min(score, .25)
        if counter:
            score = max(0, score-.25)
        status = ("contradicted" if counter and not direct else "supported" if direct and len(modalities)>=2 and not counter
                  else "plausible" if direct and support else "unverified")
        candidates.append({
            "id": id, "hypothesis": label, "status": status,
            "support_ids": support, "contradiction_ids": counter,
            "support": [catalog[r]["observation"][:300] for r in support[:5]],
            "contradictions": [catalog[r]["observation"][:300] for r in counter[:4]],
            "diagnostic_ids": checks,
            "confidence": {"score": round(score, 2), "level": "medium" if score>=.5 else "low",
                           "reasons": [f"{group_count} distinct signal groups across {len(modalities)} source types.",
                                       "Direct causal confirmation is still required."],
                           "limitations": [DIAGNOSTICS[c][0] for c in checks]}
        })

    degraded = bool(api or error or db or slow or pool or cpu or mem or oom or downstream)
    add("query_regression", "Database/query performance regression is a possible contributor.",
        [db, slow, dep], db_normal, ["query_plan", "db_resources", "deploy_compare"], degraded, bool(db or slow))
    add("pool_exhaustion", "Database connection pool exhaustion may explain the degradation.",
        [pool, db], [], ["pool_metrics", "db_resources"], degraded, bool(pool))
    add("cpu_saturation", "CPU saturation or throttling may be contributing.",
        [cpu, api], cpu_low, ["cpu_profile"], degraded, bool(cpu))
    add("memory_pressure", "Memory pressure or garbage collection may be contributing.",
        [mem, oom], mem_low, ["memory_profile"], degraded, bool(mem or oom))
    add("downstream_failure", "A downstream dependency failure may be contributing.",
        [downstream, api or error], [], ["dependency_health"], degraded, bool(downstream))
    if not any(c["status"] in ("supported","plausible") for c in candidates) and (api or error):
        add("undetermined", "Service degradation is observed; the causal mechanism is undetermined.",
            [api or error], [], ["collect_telemetry", "dependency_health"], True, True)
    order = {"supported": 0, "plausible": 1, "unverified": 2, "contradicted": 3}
    return sorted(candidates, key=lambda c: (order[c["status"]], -c["confidence"]["score"], c["id"]))


class ReviewDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    preferred_id: str | None
    diagnostic_ids: list[str] = Field(max_length=4)


def verify_candidates(candidates, catalog):
    """Validate handoff integrity; rank only hypotheses referencing actual observations."""
    refs = {row["id"]: row for row in catalog}
    verified = []
    for candidate in candidates:
        support = candidate["support_ids"]
        counter = candidate["contradiction_ids"]
        if set(support) & set(counter) or not set(support+counter) <= refs.keys():
            continue
        if candidate["status"] == "supported" and (counter or len({refs[i]["evidence_type"] for i in support}) < 2):
            continue
        if not set(candidate["diagnostic_ids"]) <= DIAGNOSTICS.keys():
            continue
        verified.append(candidate)
    order = {"supported": 0, "plausible": 1, "unverified": 2, "contradicted": 3}
    return sorted(verified, key=lambda c: (order[c["status"]], -c["confidence"]["score"], c["id"]))


def validate_review(raw, candidates):
    decision = ReviewDecision.model_validate_json(raw)
    by_id = {c["id"]: c for c in candidates}
    eligible = [c for c in candidates if c["status"] in ("supported","plausible")]
    if decision.preferred_id is not None:
        preferred = by_id.get(decision.preferred_id)
        # Reviewer may break a tie, not override evidence-backed rank.
        if not eligible or not preferred or preferred["status"] != eligible[0]["status"] or preferred["confidence"]["score"] != eligible[0]["confidence"]["score"]:
            raise ValueError("Review conflicts with deterministic verification")
        allowed = set(preferred["diagnostic_ids"])
    else:
        allowed = {"collect_telemetry"}
    if len(set(decision.diagnostic_ids)) != len(decision.diagnostic_ids) or not set(decision.diagnostic_ids) <= allowed:
        raise ValueError("Unknown or unsupported diagnostic")
    return decision


def review_enabled():
    return os.getenv("OPSPILOT_AGENT_LLM_REVIEW", "0") == "1"


def review_hypotheses(candidates):
    """One optional bounded model call; only derived features, never raw logs/report text."""
    from app.llm import LLMRequest, build_router_from_env

    features = [{k:c[k] for k in ("id","status","support_ids","contradiction_ids","diagnostic_ids")}
                | {"score": c["confidence"]["score"]} for c in candidates]
    prompt = ("Select the best evidence-supported candidate, only among equally top ranked candidates. "
              "Return JSON exactly with preferred_id (string or null) and diagnostic_ids (array of up to four IDs "
              "allowed by that candidate; if null use collect_telemetry only). Do not invent IDs or facts.\n"
              + json.dumps(features))
    async def ask():
        async with asyncio.timeout(5):
            return await build_router_from_env().generate(LLMRequest(
                prompt=prompt, system_instruction="Return only the requested JSON object. No markdown.", max_output_tokens=256))
    try:
        result = asyncio.run(ask())
        decision = validate_review(result.answer, candidates)
        return AgentOutput({"preferred_id":decision.preferred_id,"diagnostic_ids":decision.diagnostic_ids,
                            "model":result.model,"provider":result.provider}, "completed",
                           "Structured reviewer decision validated against deterministic evidence.")
    except Exception:
        return AgentOutput(None, "fallback", "LLM reviewer unavailable or invalid; deterministic ranking retained.")


def remediation_plan(candidates, review=None):
    # Only proposals, never actual system operations. Model cannot invent commands.
    eligible = [c for c in candidates if c["status"] in ("supported","plausible")]
    ids = list(review["diagnostic_ids"]) if review else []
    if eligible:
        ids += eligible[0]["diagnostic_ids"]
        # At least one differentiating check for a plausible competing explanation.
        for other in eligible[1:2]:
            ids += other["diagnostic_ids"][:1]
        # Pool measurements help distinguish a common, unverified DB alternative.
        if eligible[0]["id"] == "query_regression":
            ids.append("pool_metrics")
    else:
        ids.append("collect_telemetry")
    return [{"id": i, "description": DIAGNOSTICS[i][0], "risk": DIAGNOSTICS[i][1],
             "status":"proposed", "execution_enabled":False} for i in _unique(ids)]
