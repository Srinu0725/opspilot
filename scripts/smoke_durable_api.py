"""Disposable test records only. Run against an explicitly selected test API.

Requires named viewer/engineer/operator workspace keys in the process env.
Never print or persist keys. The default target is loopback.
"""
import os
from uuid import uuid4
import time
import httpx


def main():
    base=os.getenv("OPSPILOT_SMOKE_URL","http://127.0.0.1:8002")
    headers=lambda role:{"Authorization":"Bearer "+os.environ["OPSPILOT_SMOKE_"+role.upper()]}
    with httpx.Client(base_url=base,trust_env=False,timeout=10) as c:
        for _ in range(60):
            try:
                if c.get("/ready").status_code==200:break
            except httpx.HTTPError:pass
            time.sleep(.5)
        else:raise RuntimeError("API not ready.")
        assert c.get("/health").json()["auth_enabled"] is True
        assert c.get("/api/access/session").status_code==401
        assert c.get("/api/access/session",headers=headers("viewer")).json()["role"]=="viewer"
        body={"service":"payment-api","description":"Durable smoke "+str(uuid4()),"start_time":"2026-10-19T14:35:00Z","end_time":"2026-10-19T14:55:00Z"}
        assert c.post("/incidents",headers=headers("viewer"),json=body).status_code==403
        created=c.post("/incidents",headers=headers("engineer"),json=body)
        assert created.status_code==202,created.text
        i=created.json()["incident_id"]
        for _ in range(60):
            s=c.get(f"/incidents/{i}/status",headers=headers("viewer"))
            s.raise_for_status()
            if s.json()["status"]=="COMPLETED":break
            if s.json()["status"]=="FAILED":raise RuntimeError("Worker failed.")
            time.sleep(.5)
        else:raise RuntimeError("Worker did not complete.")
        report=c.get(f"/incidents/{i}",headers=headers("viewer")).json()["report"]
        assert report["root_cause_hypotheses"][0]["id"]=="query_regression"
        assert c.get(f"/incidents/{i}/audit",headers=headers("viewer")).json()["events"][-1]["event"]=="completed"
        assert any(x["id"]==i for x in c.get("/incidents",headers=headers("viewer")).json()["incidents"])
        action={"action_id":"query_plan","decision":"approved","reason":"Disposable diagnostic review only"}
        assert c.post(f"/incidents/{i}/reviews",headers=headers("engineer"),json=action).status_code==403
        review=c.post(f"/incidents/{i}/reviews",headers=headers("operator"),json=action)
        review.raise_for_status()
        assert review.json()["execution_enabled"] is False
        upload=c.post("/incidents/upload",headers=headers("engineer"),data={"service":"auth-api"},
                      files={"file":("smoke.txt","Authentication timeout observed","text/plain")})
        upload.raise_for_status()
        j=upload.json()["incident_id"]
        cancelled=c.post(f"/incidents/{j}/cancel",headers=headers("engineer"))
        assert cancelled.status_code in (200,409)
        if cancelled.status_code==200:
            assert c.get(f"/incidents/{j}/status",headers=headers("viewer")).json()["status"]=="CANCELLED"
        print("PASS: readiness, authentication, role checks, durable job, audit, diagnostic review, upload and cancellation.")


if __name__=="__main__":main()
