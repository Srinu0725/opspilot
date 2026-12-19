# OpsPilot 1.3 — reliability, access control, evaluation and CI

Incremental upgrade for the repository that already has OpsPilot-LiveLab-Upgrade. Do not replace the existing project with this directory. Extract the archive into the project root preserving paths. No .env, database volume, dependency lockfile or earlier migration is replaced.

## What's new

- The main FastAPI worker now polls a PostgreSQL-compatible durable job table. New incident and queued job are committed together. New UI uploads also queue asynchronously at POST /incidents/upload. Older synchronous /incidents/investigate, /api/investigate and direct MCP tools remain compatibility paths and are not durable jobs.
- Claims use a conditional update; each claim has a unique lease token and a 45-second renewable lease, one worker per API process, 3-attempt maximum, bounded attempt deadline, and 2^attempt-second backoff for worker exceptions. The persisted incident/report and terminal job state change together. Stale or cancelled attempts cannot write results. In-flight progress is snapshotted on a one-second heartbeat; final agent results are still in the report.
- Graceful shutdown releases an owned claim for retry, abrupt shutdown is recovered after the lease expires. Work is at least once, never claimed exactly-once; an already-running Python thread or network call may continue until its own deadline even after logical cancellation. All investigation operations are read-only.
- Recent history now queries the server (up to 50 recent incidents) instead of relying solely on browser history. The Audit tab shows job transitions and actors. User requests to create a job are not automatically deduplicated: submitting again creates another incident. Previously persisted incidents keep their data; old in-flight rows with no job are not automatically requeued.
- Optional named access keys: viewer (incident/report read, metrics, runbook search and job audit), engineer (viewer permissions plus investigation creation/cancellation and chat), operator (engineer rights plus diagnostic approval and MCP bridge). With no access-key config local development remains open; the existing local review token still protects review calls. In secured mode, the browser prompts for a key and holds it only in memory. Operator review records the named operator, not an executor. All roles have access to the same workspace; no tenant isolation.
- Trace queries request slow traces explicitly, then supplement with a general sample. Ingestion may lag and results are bounded, not exhaustive; empty/short traces do not disprove latency measurements. No trace span analysis or action execution is added.
- Repeatable synthetic evaluation with abstention, missing baseline, failed sources, reference integrity and no-execution assertions. 10 designed scenarios, 3 repeats per default run; not production or held-out accuracy. Synthetic runbooks may be unavailable because these scenarios are not real services.
- GitHub Actions workflow includes targeted Python/JS tests, evaluation, build/lint, migration and HTTP smoke against a disposable PostgreSQL service. No automatic cloud deploy, credentials or paid services are set up.

## 1. Apply and test

Reset the lab fault to healthy if needed. Stop the running backend and Vite with Ctrl+C. Review and checkpoint your existing Git changes. Back up important database data.

```powershell
$env:OPSPILOT_LIGHTWEIGHT_RAG = "1"
python -m pytest tests/test_service_and_latency.py tests/test_llm_router.py tests/test_llm_streaming.py tests/test_multiagent_investigation.py tests/test_live_lab_and_reviews.py tests/test_durable_jobs_and_access.py -q
python -m scripts.evaluate_readiness --repeats 3 --output readiness-eval.json
docker compose up -d postgres
python -m alembic upgrade head
python -m alembic current
```

Expected: 104 targeted Python tests pass; 30 synthetic runs pass; migration f3b15f9af527 (head). Use the existing DATABASE_URL in .env or set your previously working PostgreSQL URL. Do not reset PostgreSQL. Do not commit a generated evaluation artifact unless intended.

```powershell
cd frontend
node --test tests/chat-stream.test.js
npm run build
npm run lint
cd ..
```

## 2. Restart in local mode first

Leave Docker telemetry running; no new telemetry images or ports. In the backend terminal:

```powershell
Remove-Item Env:OPSPILOT_ACCESS_KEYS -ErrorAction SilentlyContinue
$env:OPSPILOT_LIGHTWEIGHT_RAG = "1"
$env:OPSPILOT_LAB_ENABLED = "1"
$env:OPSPILOT_AGENT_LLM_REVIEW = "0"
python -m uvicorn app.main:app --host 127.0.0.1 --port 8002
```

Use the existing review token if desired in local mode. If absent generate one using Python secrets as in the previous upgrade. In a new terminal:

```powershell
Invoke-RestMethod http://127.0.0.1:8002/ready
Invoke-RestMethod http://127.0.0.1:8002/health
cd frontend
npm run dev
```

Expected version 1.3.0, lab_enabled true, auth_enabled false. Test Explore demo and Investigate live lab; open Audit and click Load audit records. The latest traces may not yet include slow entries before Tempo ingests them. Use a fresh baseline and fault interval from the earlier notes. For recovery, create an incident, restart the API promptly, then reopen Incident history and check status. A hard crash may take up to the lease interval for recovery. A very fast demo may finish before shutdown, so use the live lab or a mocked test to validate recovery. Review cancellation behavior before sharing with others.

## 3. Enable and verify key-based roles (optional)

Stop the API again. In the same backend PowerShell session, create unique random keys. These are local-only private credentials; do not send them to chat, log them, or commit them into Git.

```powershell
$viewer = python -c "import secrets; print(secrets.token_urlsafe(32))"
$engineer = python -c "import secrets; print(secrets.token_urlsafe(32))"
$operator = python -c "import secrets; print(secrets.token_urlsafe(32))"

$env:OPSPILOT_ACCESS_KEYS = (@{
    viewer = @{ role = "viewer"; token = $viewer }
    engineer = @{ role = "engineer"; token = $engineer }
    operator = @{ role = "operator"; token = $operator }
} | ConvertTo-Json -Compress -Depth 4)

python -m uvicorn app.main:app --host 127.0.0.1 --port 8002
```

Display a key ONLY in a private local terminal when needed (or copy it locally using Set-Clipboard); refresh the frontend and enter it at the workspace access screen. Sign out and test each role. A reload requires the key again. Review the operator proposal without executing anything. To return to local development, stop the API, Remove-Item Env:OPSPILOT_ACCESS_KEYS and restart.

For an HTTP test against a DISPOSABLE local database (creates two test records; not for production), open a second private PowerShell terminal and set OPSPILOT_SMOKE_VIEWER, OPSPILOT_SMOKE_ENGINEER, OPSPILOT_SMOKE_OPERATOR to the corresponding keys, then run:

```powershell
python -m scripts.smoke_durable_api
```

## Verification and limitations

Targeted 104 backend tests (including concurrency, lease fencing, cancellation, retries and role access), 5 JS parser tests, build/lint, synthetic evaluation, additive SQLite migration, real HTTP lifecycle smoke, and Chromium desktop/mobile access-role and audit smoke passed in the build workspace. PostgreSQL, GitHub Actions and the actual Tempo slow-search query must still be verified on your machine/CI. Access keys are long random bearer credentials for a shared workspace, not a full authentication/identity product. No HTTPS, password login, SSO, per-incident ownership, key expiry, distributed rate limiting, comprehensive access auditing, external cloud connection or production deployment is included. Do not publicly expose the local unsecured API or lab. Use TLS, managed identity and proper access isolation before an internet-facing release. No production-changing actions are available. The prior lab is opt-in and retains no fabricated telemetry fallback.
