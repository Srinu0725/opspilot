const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL || "http://127.0.0.1:8002").replace(/\/+$/, "");

async function request(path, options = {}, timeout = 30000) {
  const controller = new AbortController();
  const upstream = options.signal;
  let timedOut = false;
  const abort = () => controller.abort();
  if (upstream?.aborted) abort();
  else upstream?.addEventListener("abort", abort, { once: true });
  const timer = setTimeout(() => { timedOut = true; controller.abort(); }, timeout);
  try {
    const response = await fetch(API_BASE_URL + path, { ...options, signal: controller.signal });
    if (!response.ok) {
      const raw = await response.text();
      let detail = raw;
      try { const parsed = JSON.parse(raw); detail = typeof parsed.detail === "string" ? parsed.detail : (parsed.detail?.message || raw); } catch { /* plain response */ }
      throw new Error(`Request failed (${response.status}): ${detail.slice(0, 500)}`);
    }
    return await response.json();
  } catch (error) {
    if (timedOut) throw new Error("Request timed out. Try again or inspect the available incident evidence.");
    if (controller.signal.aborted) throw new DOMException("Request cancelled", "AbortError");
    throw error;
  } finally {
    clearTimeout(timer);
    upstream?.removeEventListener("abort", abort);
  }
}
function json(method, body, signal) {
  return { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), signal };
}
export const getHealth = (signal) => request("/health", { signal }, 5000);
export const getServiceMetrics = (service = "payment-api", signal) => request("/api/metrics/" + encodeURIComponent(service), { signal });
export const createIncident = (data, signal) => request("/incidents", json("POST", data, signal));
export const getIncident = (id, signal) => request("/incidents/" + encodeURIComponent(id), { signal });
export const getIncidentStatus = (id, signal) => request("/incidents/" + encodeURIComponent(id) + "/status", { signal });
export const searchRunbooks = (service, query, signal) => request("/api/runbook", json("POST", { service, query, top_k: 5 }, signal));
export function investigateService(service, file, signal) {
  const actualFile = file instanceof File ? file : file?.file;
  if (!(actualFile instanceof File)) throw new Error("Choose an incident report file.");
  const body = new FormData();
  body.append("service", service.trim()); body.append("file", actualFile);
  return request("/incidents/investigate", { method: "POST", body, signal }, 90000);
}
export async function callMcpTool(tool, args = {}, signal) {
  const result = await request("/api/mcp/call", json("POST", { tool, arguments: args }, signal), 60000);
  if (result.is_error) throw new Error(result.content?.map(item => item.text).join("\n") || "MCP tool returned an error.");
  return result;
}
export const chatWithOpsPilot = (question, history = [], context = {}, signal) =>
  request("/api/chat", json("POST", { question, history, context }, signal), 60000);
