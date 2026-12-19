"""Illustrative synthetic regression benchmark (no provider calls or credentials).

Run from repository root:
    python -m scripts.evaluate_multiagent
The old RCA rules and new hypothesis ranking receive the same collected evidence.
This is not a benchmark of end-to-end old vs new pipeline latency or real accuracy.
"""
import os
os.environ["OPSPILOT_LIGHTWEIGHT_RAG"] = "1"
os.environ["OPSPILOT_AGENT_LLM_REVIEW"] = "0"

from contextlib import redirect_stdout
from io import StringIO
import json
from time import perf_counter

from app.observability.investigator import IncidentInvestigator
from app.observability.rca import RCAEngine
from tests.investigation_scenarios import ScenarioProvider, START, END, SERVICE

SCENARIOS = ["query_regression","pool_exhaustion","cpu_saturation","memory_pressure","downstream_failure","undetermined","healthy"]


def legacy_id(hypotheses):
    if not hypotheses:
        return "healthy"
    label = hypotheses[0]["hypothesis"].lower()
    if "database/query" in label and "regression" in label:
        return "query_regression"
    if "database/query" in label:
        return "database_degradation_unspecified"
    return "undetermined"


def evaluate():
    rows=[]
    for expected in SCENARIOS:
        before=perf_counter()
        with redirect_stdout(StringIO()):
            result=IncidentInvestigator(provider=ScenarioProvider(expected)).investigate(SERVICE, START, END)
        elapsed=round((perf_counter()-before)*1000,2)
        legacy=legacy_id(RCAEngine().analyze(result)["hypotheses"])
        candidates=result["rca_analysis"]["hypotheses"]
        proposed=candidates[0]["id"] if candidates else "healthy"
        ids={e["id"] for e in result["evidence_catalog"]}
        grounded=all(set(c["support_ids"]+c["contradiction_ids"]) <= ids for c in candidates)
        rows.append({"scenario":expected,"legacy":legacy,"multiagent":proposed,
                     "evidence_references_valid":grounded,"new_workflow_ms":elapsed})
    return {"dataset":"7 hand-authored synthetic scenarios (not a held-out or production dataset)",
            "decision_baseline":"Original RCA rules given the same evidence package",
            "legacy_top1_correct":sum(x["legacy"]==x["scenario"] for x in rows),
            "multiagent_top1_correct":sum(x["multiagent"]==x["scenario"] for x in rows),
            "scenario_count":len(rows),"cases":rows}


if __name__=="__main__":
    print(json.dumps(evaluate(),indent=2))
