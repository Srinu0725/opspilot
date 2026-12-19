# OpsPilot — Live telemetry lab and diagnostic review

Apply this incremental package after the previous MultiAgent upgrade (the one with 85 targeted Python tests). Stop the running API and Vite before replacing files. Review and checkpoint your current Git changes first; back up any valuable PostgreSQL data. Extract the files into the existing OpsPilot repository, preserving paths (not a nested OpsPilot folder). This package does not replace .env, the normal docker-compose.yml, the previous Alembic revision, any lockfile, or your database.

## What changed

- Optional, isolated payment workload generating measured HTTP latency, measured database-stage duration, errors, logs and traces. Faults intentionally inject delay; they are not actual production outages.
- Prometheus, Loki and Tempo accessed through scoped, bounded HTTP queries. Fixture service `payment-api` remains unchanged. `lab-payment-api` is explicitly enabled and never silently falls back to fixture data.
- Existing multi-agent supervisor reports real task progress and incorporates an optional trace evidence specialist. Agent progress for a running job is held in the API process and polled from the existing status endpoint; final agent results remain in the incident report. Upload-only investigations do not provide the same progress updates.
- Trace evidence is contextual, not confirmation of a root cause. The lab has no real deployment feed; deployment evidence is unavailable rather than fabricated. Missing metrics remain missing.
- Diagnostic proposals requiring operator review can be approved or rejected with a reason. The decision is persisted in an additive database table. No rollback, SQL query, production change or other action is performed by approval. A shared local operator token protects decisions; this is not production identity/RBAC.
- /health is process liveness; /ready checks the database and required schema. The lab is off by default.

## 1. Local regression and database migration

From the repository root in PowerShell, using your existing Python 3.12 virtualenv:

```powershell
git status
git diff --check
$env:OPSPILOT_LIGHTWEIGHT_RAG = "1"
python -m pytest tests/test_service_and_latency.py tests/test_llm_router.py tests/test_llm_streaming.py tests/test_multiagent_investigation.py tests/test_live_lab_and_reviews.py -q
docker compose up -d postgres
docker exec opspilot-postgres pg_isready -U opspilot -d opspilot
# Use your existing database URL from .env if different:
$env:DATABASE_URL = "postgresql+asyncpg://opspilot:opspilot@127.0.0.1:5434/opspilot"
python -m alembic upgrade head
python -m alembic current
```

Expected: 95 targeted tests pass; database accepts connections; Alembic head c8759a2101c2. This is an additive migration, not a reset. Do not downgrade or remove volumes to solve connection issues.

```powershell
cd frontend
node --test tests/chat-stream.test.js
npm run build
npm run lint
cd ..
```

Expected: five frontend parser tests pass; build and lint succeed. The dependency lockfile is unchanged from the previous upgrade.

## 2. Start the isolated lab

Requires Docker Desktop running. Use a distinct Compose project so the existing PostgreSQL stack is untouched. The four lab containers use loopback host ports only.

```powershell
docker compose -p opspilot-lab -f compose.telemetry.yml up -d --build
docker compose -p opspilot-lab -f compose.telemetry.yml ps
Invoke-RestMethod http://127.0.0.1:8015/health
Invoke-RestMethod http://127.0.0.1:9095/-/ready
Invoke-RestMethod http://127.0.0.1:3105/ready
Invoke-RestMethod http://127.0.0.1:3205/ready
```

Readiness can take time. If any service is not ready, check:
```powershell
docker compose -p opspilot-lab -f compose.telemetry.yml logs --tail 80
```

Do not expose these unauthenticated development-only ports to the internet. The stack needs local compute and image downloads but no paid telemetry vendor.

## 3. Restart OpsPilot with lab and local review enabled

In a new backend terminal, activate your existing virtualenv and set the same database URL as step 1 if not in .env. The token remains local to your machine; never commit it, paste it into chat, or include it in screenshots.

```powershell
$env:OPSPILOT_LIGHTWEIGHT_RAG = "1"
$env:OPSPILOT_LAB_ENABLED = "1"
$env:OPSPILOT_AGENT_LLM_REVIEW = "0"
$env:OPSPILOT_REVIEW_TOKEN = (python -c "import secrets; print(secrets.token_urlsafe(32))")
# Only display this in your private terminal if you need it for the UI.
$env:OPSPILOT_REVIEW_TOKEN
python -m uvicorn app.main:app --host 127.0.0.1 --port 8002
```

In another terminal:
```powershell
Invoke-RestMethod http://127.0.0.1:8002/health
Invoke-RestMethod http://127.0.0.1:8002/ready
cd frontend
npm run dev -- --host 127.0.0.1
```

Open the printed Vite URL. Enter the workspace and confirm both the normal demo and Investigate live lab are available. LLM reviewer is off here to keep this telemetry test deterministic; existing chat provider remains independently configured.

## 4. Generate a measurable incident

First ensure healthy mode, then let the background workload build a fresh healthy baseline:
```powershell
Invoke-RestMethod http://127.0.0.1:8015/mode -Method Post -ContentType "application/json" -Body (@{mode="healthy"} | ConvertTo-Json)
Start-Sleep -Seconds 90
Invoke-RestMethod http://127.0.0.1:8015/mode -Method Post -ContentType "application/json" -Body (@{mode="query_regression"} | ConvertTo-Json)
Start-Sleep -Seconds 65
```

Click **Investigate live lab** promptly. It investigates roughly the most recent minute against the preceding minute. The lab measures rolling 30-second gauge samples, so results vary by time and workload. Expect a slower database stage and correlated logs; a hypothesis and evidence gaps, not guaranteed confidence or a hardcoded root cause. Check Overview, Agents, Timeline, Traces and Runbooks. Tempo search can lag ingestion. Retry after a fresh healthy baseline if the time window is stale; lack of data is a legitimate result and does not trigger fake telemetry.

In Reviews, if a completed incident offers diagnostic proposals requiring operator review, enter the private token, approve or reject one with a reason, and refresh to confirm persistence. A recorded review never executes the proposal. Repeat with the demo if the live lab has no eligible proposal.

Reset to healthy after testing:
```powershell
Invoke-RestMethod http://127.0.0.1:8015/mode -Method Post -ContentType "application/json" -Body (@{mode="healthy"} | ConvertTo-Json)
```

Optional: after a fresh healthy baseline, use mode `downstream_timeout` to produce actual lab HTTP 504 responses with injected downstream delay. Do not run this against production.

Stop lab without touching normal database:
```powershell
docker compose -p opspilot-lab -f compose.telemetry.yml down
```

## Validation and limitations

Validated in build workspace: 95 targeted Python tests; 5 JS streaming parser tests; Vite build/lint; additive migration on temporary SQLite; real FastAPI + browser smoke test with mock Prometheus/Loki/Tempo HTTP responses, including progress, traces, source labels, review persistence, and mobile width. Lab workload timings tested locally. Docker engine was unavailable, so actual image startup, ingestion/query compatibility with these real container versions, and the PostgreSQL migration still require the above machine-level smoke test. Do not describe the project as production-connected or fully hardened until these and further checks pass. Single-process running progress is not durable; the shared review credential is not production authorization; there is no action executor. Live cloud monitoring, real deployment integrations, multi-user auth/RBAC, durable workers and larger evaluation/load tests are future work.
