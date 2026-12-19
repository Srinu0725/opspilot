# OpsPilot — editable services and latency hardening

Apply this incremental patch on top of the redesigned frontend and the supplied backend at commit 1afa27a. It contains changed source files and one new regression test; it does not replace the landing artwork, package lockfile, .env, database schema or telemetry files.

## Local setup (PowerShell)

Stop FastAPI, MCP and Vite before extracting the patch in your OpsPilot repository root. Save any existing local changes first, so they can be reviewed or restored.

Start the database if necessary:
```powershell
docker compose up -d postgres
```

In an API terminal, from the project root:
```powershell
.\.venv\Scripts\Activate.ps1
$env:OPSPILOT_LIGHTWEIGHT_RAG = "1"
$env:OPSPILOT_MCP_URL = "http://127.0.0.1:8000/mcp"
python -m uvicorn app.main:app --host 127.0.0.1 --port 8002
```

In another terminal, start MCP only if not already running:
```powershell
.\.venv\Scripts\Activate.ps1
$env:OPSPILOT_LIGHTWEIGHT_RAG = "1"
$env:MCP_PORT = "8000"
python -m app.mcp_server
```

Frontend:
```powershell
cd frontend
$env:VITE_API_BASE_URL = "http://127.0.0.1:8002"
npm run dev
```

No new application dependency or database migration is required. Keep existing Gemini key and database configuration. For deployed environments set OPSPILOT_MCP_URL explicitly to the real MCP endpoint.

## Test

1. Explore demo: verify payment-api metrics and root cause hypothesis.
2. New incident: change the service to auth-api and enter "Login timeout after deployment." Submit. Expect an unverified report analysis, no inherited payment-api measurements.
3. Upload report: type a different service and upload a text/Markdown report. Reported values are marked unverified. If a report explicitly names a different service, claims are excluded.
4. Reopen each incident from history; dashboard, runbooks, and assistant should use its service.
5. Ask "Summarize the current incident", "What evidence is missing?" and "What should we do next?" These use existing structured evidence without an LLM call.
6. Ask a reasoning question such as "What evidence would distinguish a query plan regression from connection pool exhaustion?" Inspect timing and response.

```powershell
$body = @{
    question = "What evidence would distinguish a query plan regression from connection pool exhaustion?"
    history = @()
    context = @{ service = "payment-api"; database_latency_ms = 1120; api_p95_ms = 1460 }
} | ConvertTo-Json -Depth 5

Measure-Command {
    $result = Invoke-RestMethod "http://127.0.0.1:8002/api/chat" -Method Post -ContentType "application/json" -Body $body -TimeoutSec 40
}
$result | ConvertTo-Json
```

The response includes latency_ms and model on success. The FastAPI logs record outcome and elapsed_ms. Chat has a 30-second model request budget, a 1024-output-token limit, smaller context/history caps and one SDK attempt. MCP gets a 25-second request budget. Metrics and runbook quick actions use their direct REST routes instead of opening MCP sessions. Synchronous investigations run outside the async event loop. Timeout is not evidence of faster successful remote inference. There is no token streaming yet.

Run the new regression tests from project root:
```powershell
$env:OPSPILOT_LIGHTWEIGHT_RAG = "1"
.\.venv\Scripts\python.exe -m pytest tests/test_service_and_latency.py -q
```

Validation performed: 11 regression tests, npm build/lint, and browser interaction tests against actual FastAPI with isolated SQLite; model calls in tests were mocked. PostgreSQL, real Gemini latency, and deployed MCP must still be verified on the target machine.

## Data limitations

Service names can be entered freely within the documented identifier validation. Local metrics, logs, deployments, and runbooks must exist for that specific service; payment-api is the only supplied fixture. Without independently available telemetry, the platform provides report-only/description-only findings with zero evidence-confidence, explicit limitations, and no fabricated operational data. Other services require adding their telemetry or connecting an observability provider. Existing report history is retained.
