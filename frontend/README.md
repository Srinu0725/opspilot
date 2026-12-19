# OpsPilot — UI redesign

This is a dashboard-first React/Vite frontend based on the approved OpsPilot human–AI collaboration design. It is intended as a replacement for the `frontend/` directory of OpsPilot (baseline commit `1afa27a`). There are no backend or migration changes.

## Run locally

1. Start the existing FastAPI application on port 8002 and the MCP server on port 8000, with the local database and lightweight RAG configured as before.
2. In this directory:

   ```powershell
   npm ci
   $env:VITE_API_BASE_URL = "http://127.0.0.1:8002"
   npm run build
   npm run lint
   npm run dev -- --host 127.0.0.1 --port 5173 --strictPort
   ```

3. Open http://127.0.0.1:5173. **Start investigating** opens the dashboard without an upload requirement. **Explore demo** creates and polls a real investigation using the supplied payment-api fixture and known October 19 investigation window.

## What changed

- Full-viewport landing page, independent background art, Pilot brand, accessible HTML headings and functional buttons.
- Unified dashboard, responsive navigation, actual latency series and deployment marker, evidence score, logs, timeline, runbook search, findings.
- New incident dialog supports description/time window and real multipart report uploads.
- Recent investigation IDs and titles are kept on this device. Selecting a record fetches the persisted API report; the existing backend has no global list endpoint.
- Floating assistant retains conversation within the mounted workspace, uses the selected incident as context, renders Markdown, provides deterministic summaries without Gemini, and retains MCP tool actions.
- Client-side timeout (60 seconds for chat and MCP), elapsed-time feedback, stop and retry. Stopping a request stops the browser from waiting; it does not guarantee termination of server-side inference.
- Telemetry is explicitly labeled local/simulated. The current RCA evidence score is heuristic; it is not a statistical probability.

## Existing backend limits

The frontend uses the existing REST JSON responses. Real token streaming, cross-session chat persistence, live telemetry, full incident-list API, support for additional services and multi-agent progress events require backend work. This update does not implement those services or promise faster remote inference. The backend accepts uploaded incident reports as unverified context. Only payment-api is exposed because it is the only supplied telemetry fixture.

Deployment: set VITE_API_BASE_URL to your actual FastAPI host when building for production; ensure that host's CORS configuration allows the frontend origin. Do not put any API keys or secrets into VITE variables.

## Validation

Run npm run build and npm run lint. Check both entry buttons, submit a demo and inspect RCA, logs, runbooks and history. Upload the existing example incident report, then open the assistant from the bottom-right icon and ask for a summary. Test a free-tier Gemini follow-up only if configured.
