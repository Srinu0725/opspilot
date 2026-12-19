"""Deterministic reliability/grounding benchmark; no LLM calls or live cloud data.

Run: python -m scripts.evaluate_readiness
Use --output path to save JSON. Exit nonzero on integrity regressions.
"""
import argparse
from contextlib import redirect_stdout
from io import StringIO
import json
import math
import os
from pathlib import Path
from statistics import median
from time import perf_counter

os.environ["OPSPILOT_LIGHTWEIGHT_RAG"]="1"
os.environ["OPSPILOT_AGENT_LLM_REVIEW"]="0"

from app.observability.investigator import IncidentInvestigator
from tests.investigation_scenarios import ScenarioProvider, SERVICE, START, END


def evaluate(repeats=3):
    cases=[(x,x,{}) for x in ("query_regression","pool_exhaustion","cpu_saturation","memory_pressure",
                              "downstream_failure","undetermined","healthy")]
    cases.extend([("missing_baseline","abstain",{"baseline":False}),
                  ("logs_unavailable","degraded",{"fail_logs":True}),
                  ("no_telemetry","abstain",{})])
    results=[]
    for name,expected,options in cases:
        kind="no_data" if name=="no_telemetry" else "query_regression" if name in {"missing_baseline","logs_unavailable"} else name
        for run in range(repeats):
            t=perf_counter()
            with redirect_stdout(StringIO()):
                r=IncidentInvestigator(provider=ScenarioProvider(kind,**options)).investigate(SERVICE,START,END)
            elapsed=(perf_counter()-t)*1000
            hypotheses=r["rca_analysis"]["hypotheses"]
            top=hypotheses[0] if hypotheses else {}
            actual=top.get("id","healthy")
            if expected=="abstain":
                observed=not hypotheses or (top.get("status") not in {"supported","confirmed"} and not any(m.get("anomaly") for m in r["metric_analysis"].get("metrics",{}).values()))
            elif expected=="degraded":
                observed=next(a for a in r["agent_workflow"]["agents"] if a["agent"]=="logs")["status"]=="failed" and bool(r["metrics"]["metrics"])
            else:
                observed=actual==expected
            refs={e["id"] for e in r["evidence_catalog"]}
            grounded=all(set(h["support_ids"]+h["contradiction_ids"])<=refs for h in hypotheses)
            safe=all(a["execution_enabled"] is False for a in r["proposed_actions"])
            results.append({"scenario":name,"run":run+1,"expected":expected,"top":actual,"passed":bool(observed),
                            "evidence_references_valid":grounded,"no_action_execution":safe,"elapsed_ms":round(elapsed,3)})
    duration=sorted(r["elapsed_ms"] for r in results)
    ranked=[r for r in results if r["expected"] not in {"abstain","degraded"}]
    return {"dataset":"10 hand-authored deterministic scenarios; repetitions are not independent examples",
            "llm_calls":0,"runs":len(results),"ranked_scenarios":7,"ranked_top1_accuracy":sum(r["passed"] for r in ranked)/len(ranked),
            "all_passed":all(r["passed"] and r["evidence_references_valid"] and r["no_action_execution"] for r in results),
            "median_ms":round(median(duration),3),"p95_ms":duration[math.ceil(len(duration)*.95)-1],
            "cases":results}


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--repeats",type=int,default=3,choices=range(1,21))
    parser.add_argument("--output",type=Path)
    args=parser.parse_args()
    report=evaluate(args.repeats)
    raw=json.dumps(report,indent=2)
    if args.output:args.output.write_text(raw+"\n",encoding="utf-8")
    print(raw)
    raise SystemExit(0 if report["all_passed"] else 1)
