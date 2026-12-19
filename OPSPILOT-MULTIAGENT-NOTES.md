# OpsPilot — cumulative streaming + multi-agent investigation upgrade

## Scope

This patch **replaces the separate pending SSE patch** and builds on the already working UI/service-latency upgrade. It includes the unified LLM provider source and tests, real streaming, specialist tool agents, a bounded supervisor, evidence-linked alternative RCA, deterministic verification, a diagnostic recommendation policy, an Agents dashboard view and an initial synthetic evaluation harness. The legacy Google ADK entry point is untouched and the active investigation path has no ADK or LangGraph dependency.

No database migration or new dependency is required if the previous LLM provider tests passed. The existing incident JSON report column persists the workflow trace, evidence catalog, and proposed actions. The JSON and SSE chat contracts are preserved. No .env, real secrets, images or generated frontend bundles are included. No live production remediation tools or authenticated approval workflow are included.

## Apply once

Stop the backend and frontend, inspect your current git diff, and checkpoint your existing working changes. Download this single archive and extract its contents into the existing OpsPilot root. Do not delete the rest of the repository. If you edited any listed files yourself, review the changes before overwriting.

From the activated Python 3.12 virtual environment:

```powershell
$env:OPSPILOT_LIGHTWEIGHT_RAG = "1"
$env:OPSPILOT_AGENT_LLM_REVIEW = "0"
python -m pytest tests/test_service_and_latency.py tests/test_llm_router.py tests/test_llm_streaming.py tests/test_multiagent_investigation.py -q
python -m scripts.evaluate_multiagent
cd frontend
node --test tests/chat-stream.test.js
npm run build
npm run lint
cd ..
```

Expected targeted regression result: 85 Python tests and 5 JavaScript tests. The evaluation uses seven hand-authored synthetic cases, not a held-out production dataset; the original RCA rules are compared against the new ranking with the same evidence package. The baseline is reasoning-only, not a measured comparison of old and new end-to-end workflows.

Restart backend in your existing terminal using the configured private key and database:

```powershell
$env:OPSPILOT_LIGHTWEIGHT_RAG = "1"
$env:OPSPILOT_AGENT_LLM_REVIEW = "0"
$env:OPSPILOT_LLM_PROVIDER = "gemini"
$env:GEMINI_MODEL = "gemini-3.5-flash-lite"
$env:OPSPILOT_LLM_TIMEOUT_SECONDS = "30"
$env:OPSPILOT_MCP_URL = "http://127.0.0.1:8000/mcp"
python -m uvicorn app.main:app --host 127.0.0.1 --port 8002
```

In another terminal:

```powershell
cd frontend
npm run dev
```

Open Explore demo, navigate to Agents, expand evidence references and compare alternate hypotheses. Check that the existing dashboard, history, chatbot and custom service report-only flow still work. Ask a fresh reasoning question in the assistant to test actual Gemini SSE; the old JSON endpoint remains available. Timing metadata reports backend TTFT and total provider duration, not browser-to-server round-trip timing.

### Optional model reviewer

After the deterministic mode is verified, set `$env:OPSPILOT_AGENT_LLM_REVIEW = "1"` in the backend terminal and restart. The reviewer uses the existing provider router and is bounded to one application-level call and five seconds; configured provider fallback may involve more than one upstream attempt. Only derived candidate IDs, evidence IDs, scores, status and allowed diagnostic IDs are sent, not raw logs, uploaded reports or runbook text. A strict response model allows only a top-ranked tied hypothesis and its allowed diagnostic IDs. Malformed, unsupported, slow or unavailable reviewer responses retain deterministic ranking. It is opt-in because model calls consume provider quota and add latency.

## Execution model

- A typed per-incident state and supervisor use a shared bounded thread pool to fan out metrics, logs and deployments and merge results in stable order.
- Each source records completed, partial, no-data, failed or timeout status, elapsed milliseconds and observation count. Timed-out synchronous local reads are discarded but may continue until their thread finishes. The pool has eight workers, a maximum of sixteen in-flight/queued submissions, and a 12-second shared tool budget; this is not a hard end-to-end deadline for every synchronous computation. Future remote adapters require their own transport deadlines and thread-safety review.
- When no independent source is available, report-only analysis is preserved; independent-evidence RCA, runbook retrieval and the optional reviewer are skipped. With partial evidence, hypotheses retain limitations. If a requested historical baseline is unavailable, incident samples are not mislabeled as historical baseline observations.
- The runbook agent uses signal-specific search queries, at most four per workflow, and returns guidance rather than telemetry.
- RCA ranks competing query, connection pool, CPU, memory and dependency hypotheses with heuristic scores, supporting and contradicting evidence IDs and source-diversity checks. Deployment correlations require an affected query change before observed database degradation, within a 24-hour lookback. This does not confirm cause; low current CPU or memory does not rule out an earlier transient spike.
- Verification checks source IDs and consistency. Diagnostics are predefined recommendations, classified read-only or requiring operator review. No tool runs them or alters production.
- The Agents tab displays the persisted completed execution trace, not simulated real-time progress; it is separate from streamed assistant text.

## Validation

Targeted backend regression tests: 85 passed. Frontend SSE parser tests: 5 passed. Production bundle and lint passed. Chromium smoke test with the real FastAPI incident worker, local telemetry, and temporary SQLite database passed (including persisted report/history, alternative hypotheses, evidence expansion and mobile width). Earlier provider streaming was validated with mocked upstream traffic and the browser. Live provider calls, actual PostgreSQL deployment, authenticated human approvals, external observability integration and held-out evaluation remain to be verified or implemented. The historical synthetic comparison is not a real-world accuracy claim.

## Next consolidated milestone

Connect real metrics/logs/traces and deployment sources, add persisted approval records, introduce live workflow events and rigorous held-out incident evaluation, and add production authentication, access controls and deployment checks. No need to install separate updates for each step.
