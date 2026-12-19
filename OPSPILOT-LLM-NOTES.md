# OpsPilot — unified LLM provider layer

## Baseline

The previous version produced a live Gemini 3.5 Flash-Lite response through FastAPI in 5,846 ms on your machine. This patch builds on the existing service/latency fix and does not change the UI, MCP tools, PostgreSQL schema or deterministic RCA pipeline.

## Integration

Stop FastAPI. From your existing OpsPilot repository root, review and commit your previously working UI/service changes before overlaying this patch. Extract the ZIP into that root. The archive contains changed files only; do not delete the rest of the repository or replace your private .env.

Run these tests using your existing Python 3.12 virtual environment:

```powershell
$env:OPSPILOT_LIGHTWEIGHT_RAG = "1"
.\.venv\Scripts\python.exe -m pytest tests/test_service_and_latency.py tests/test_llm_router.py -q
.\.venv\Scripts\python.exe -m pip check
```

The explicit httpx==0.28.1 requirement is already used by the project; if it is missing, install it in the virtual environment. There is no Groq SDK dependency. Installing from the entire requirements file is unnecessary if the existing environment works.

Start FastAPI as before:

```powershell
$env:OPSPILOT_LLM_PROVIDER = "gemini"
$env:GEMINI_MODEL = "gemini-3.5-flash-lite"
$env:OPSPILOT_LIGHTWEIGHT_RAG = "1"
$env:OPSPILOT_LLM_TIMEOUT_SECONDS = "30"
$env:OPSPILOT_MCP_URL = "http://127.0.0.1:8000/mcp"
python -m uvicorn app.main:app --host 127.0.0.1 --port 8002
```

The existing GOOGLE_API_KEY or GEMINI_API_KEY is used. To make the selected model permanent, edit only the GEMINI_MODEL line in your private .env. Existing shell variables take precedence. No API key should be shared in chat or committed.

In a second terminal, test the actual backend again:

```powershell
$body = @{
    question = "How can we distinguish a database query regression from connection pool exhaustion?"
    history = @()
    context = @{ service = "payment-api"; database_latency_ms = 1120; api_p95_ms = 1460 }
} | ConvertTo-Json -Depth 5

$result = Invoke-RestMethod "http://127.0.0.1:8002/api/chat" -Method Post -ContentType "application/json" -Body $body -TimeoutSec 40
$result | Select-Object provider, model, latency_ms, fallback_used, answer
$result.attempts | Format-Table
$result.usage | Format-List
```

With the default configuration, the response should use Gemini Flash-Lite, fallback_used=False, and one successful attempt. Actual latency depends on the provider; compare against the 5,846 ms baseline. Token usage fields are nullable if a provider does not report them. The returned model is the configured model ID, not necessarily a provider's internal resolved version.

## Architecture

- app/llm/schemas.py: typed requests, standardized text/usage/result/attempt schemas.
- app/llm/base.py: provider contract and sanitized typed errors.
- app/llm/gemini.py: asynchronous Google Gen AI SDK adapter (one attempt).
- app/llm/groq.py: optional Groq OpenAI-compatible REST adapter with HTTPX.
- app/llm/router.py: provider configuration, shared per-request deadline and at most one fallback.
- app/web_api.py: converts chat context and history into a bounded prompt, sends a separate system instruction and calls the provider-neutral router.

Future agents can use:

```python
from app.llm import LLMRequest, build_router_from_env

result = await build_router_from_env().generate(
    LLMRequest(
        prompt="Summarize these observed metrics: ...",
        system_instruction="Only draw conclusions supported by supplied evidence.",
        max_output_tokens=1024,
    )
)
```

Call this in an async function, after loading the app's environment. LLMResult includes answer, provider, model, latency_ms, fallback_used, attempts, finish_reason and usage. Server logs record provider/model/status and elapsed time without logging raw prompt, provider response body, or credentials.

## Optional failover

Gemini-only is the default. Setting a Groq key alone does not enable cross-provider sharing. If you explicitly approve transferring the same incident context to Groq and have an eligible Groq API key/model available, set these values in your private .env (or in the server shell before restarting):

```dotenv
OPSPILOT_LLM_PROVIDER=gemini
OPSPILOT_LLM_FALLBACK_PROVIDER=groq
OPSPILOT_LLM_TIMEOUT_SECONDS=30
OPSPILOT_LLM_PRIMARY_TIMEOUT_SECONDS=15
GROQ_API_KEY=your_private_key
GROQ_MODEL=your_available_text_model
```

Use your account's available text model; no default Groq model is assumed. Do not enable billing just for this test. Without configuration, fallback is disabled. Total deadline is shared (30 seconds by default; environment setting 1–50s, below the current 60s browser budget). When enabled, primary gets at most 15s by default; fallback gets the time remaining. On timeout, rate limit, or transient upstream unavailability, the router may make one fallback request. Configuration, authentication, unsupported requests/models, safety blocks or empty outputs do not trigger failover. A timed-out remote operation might continue remotely, so a fallback may consume a second provider's quota; local cancellation isn't proof of remote cancellation. No live Groq call was made during validation and no free-tier availability or pricing is guaranteed by the code.

To switch primary directly, use OPSPILOT_LLM_PROVIDER=groq, GROQ_API_KEY and GROQ_MODEL (with no fallback unless explicitly configured).

## Validation and scope

42 offline tests passed with the repository's test config, Python 3.12 and pinned google-genai 2.23.0, including regression tests, mocked Gemini SDK/client and Groq HTTP transport, typed failure routing, deadline/cancellation, and a FastAPI TestClient route test. External provider performance and authentication must be verified on the user's machine. This is not the multi-agent orchestration implementation yet: token streaming, structured model outputs/tool calls, investigation-wide budgets and integration of legacy standalone ADK agent/experimental RCA reasoner remain future work. The active deterministic investigation pipeline stays unchanged.
