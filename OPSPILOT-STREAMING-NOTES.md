# OpsPilot — real response streaming (SSE)

## What changed

This incremental patch assumes the UI/service latency and unified LLM provider patches have already been applied. It adds POST /api/chat/stream while retaining the existing POST /api/chat JSON contract, existing deterministic incident summary/evidence responses, MCP tools and dashboard. No new dependency, database migration, API key, asset or environment file is needed.

The transport invokes the Gemini SDK's native streaming method or Groq's streaming HTTP API. It does not split an already completed answer into artificial tokens. Chunks may contain several tokens. Only visible response text is forwarded; internal thought/reasoning parts are excluded.

The assistant renders incoming text immediately, then renders the completed Markdown. It reports the winning model, server time to first visible text and total backend generation time. These times exclude browser/network/proxy delay outside the backend. The existing non-streaming live baseline was 5,846 ms; streaming aims to shorten perceived waiting, not necessarily total inference time.

A request has the same total and primary provider time budgets as the JSON endpoint. A configured fallback can be tried only for transient failures before any visible text has been emitted. Failure after visible text keeps the message marked incomplete (blocked responses are removed). Incomplete messages are excluded from future history, and a retry replaces the incomplete reply rather than combining outputs. Stop aborts the browser request; cancellation propagates to the backend when disconnect is detected, but cannot guarantee the upstream provider instantly stops computation or billing.

SSE frames:
- start: server accepted the request and is waiting
- provider: identity of the provider that generated the first visible text; whether fallback was used
- delta: incremental visible text
- done: terminal success, metadata and timings; answer is assembled client-side
- error: terminal failure with safe normalized message and code (errors before SSE starts use HTTP error statuses)

## Apply locally (Windows PowerShell)

1. Review and checkpoint your working UI/LLM changes; stop the API and frontend.
2. Extract these changed files over the existing OpsPilot repository root. Do not delete other project files. The private .env is not included.
3. Run the targeted regression tests from the repository root using the existing Python 3.12 venv:

```powershell
$env:OPSPILOT_LIGHTWEIGHT_RAG = "1"
.\.venv\Scripts\python.exe -m pytest tests/test_service_and_latency.py tests/test_llm_router.py tests/test_llm_streaming.py -q
cd frontend
node --test tests/chat-stream.test.js
npm run build
npm run lint
cd ..
```

4. Restart the existing API in one terminal. Keep your previous private API key and service configuration.

```powershell
$env:OPSPILOT_LIGHTWEIGHT_RAG = "1"
$env:OPSPILOT_LLM_PROVIDER = "gemini"
$env:GEMINI_MODEL = "gemini-3.5-flash-lite"
$env:OPSPILOT_LLM_TIMEOUT_SECONDS = "30"
$env:OPSPILOT_MCP_URL = "http://127.0.0.1:8000/mcp"
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8002
```

5. In another terminal, start the Vite frontend:

```powershell
cd frontend
npm run dev
```

6. Open the dashboard, open the bottom-right assistant, ask "Compare a database query regression with connection pool exhaustion." This is a reasoning question rather than a local summary shortcut. Observe text arriving progressively and the final timing label. Test Stop, Retry, and a local "Summarize incident" action.

## Checks and limitations

Offline targeted checks: 62 Python tests, 5 Node parser tests, frontend build and lint. Tests cover provider adapters with mock upstream traffic, deadlines/failover, disconnect cleanup, unicode/line splitting, premature EOF and endpoint metadata. A Chromium smoke test against a local FastAPI server with a delayed mock provider also passed: visible first delta before completion, Markdown, timing label, interruption, Retry and Stop. Live Gemini/Groq streaming with real API keys must still be tested in your environment. Reverse proxies or hosting platforms may buffer responses despite the no-cache/no-transform/X-Accel-Buffering headers; validate a deployed API separately. This patch does not add multi-agent orchestration.
