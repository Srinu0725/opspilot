import { readChatEvents } from "./stream.js";
const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL || "http://127.0.0.1:8002").replace(/\/+$/, "");

let workspaceToken = "";
export function setWorkspaceToken(token) { workspaceToken = token; }
function accessHeaders(headers = {}) {
  return { ...headers, ...(workspaceToken ? { Authorization: "Bearer " + workspaceToken } : {}) };
}

async function request(path, options = {}, timeout = 30000) {
  const controller = new AbortController();
  const upstream = options.signal;
  let timedOut = false;
  const abort = () => controller.abort();
  if (upstream?.aborted) abort();
  else upstream?.addEventListener("abort", abort, { once: true });
  const timer = setTimeout(() => { timedOut = true; controller.abort(); }, timeout);
  try {
    const response = await fetch(API_BASE_URL + path, { ...options, headers: accessHeaders(options.headers), signal: controller.signal });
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
  return request("/incidents/upload", { method: "POST", body, signal });
}
export async function callMcpTool(tool, args = {}, signal) {
  const result = await request("/api/mcp/call", json("POST", { tool, arguments: args }, signal), 60000);
  if (result.is_error) throw new Error(result.content?.map(item => item.text).join("\n") || "MCP tool returned an error.");
  return result;
}
export const chatWithOpsPilot = (question, history = [], context = {}, signal) =>
  request("/api/chat", json("POST", { question, history, context }, signal), 60000);

export async function streamChatWithOpsPilot(question, history = [], context = {}, onEvent, signal) {
  const controller = new AbortController();
  const abort = () => controller.abort();
  if (signal?.aborted) abort();
  else signal?.addEventListener("abort", abort, { once: true });
  let timedOut = false;
  const timer = setTimeout(() => { timedOut = true; controller.abort(); }, 60000);
  try {
    const response = await fetch(API_BASE_URL + "/api/chat/stream", {
      ...json("POST", { question, history, context }, controller.signal),
      headers: accessHeaders({ "Content-Type": "application/json", "Accept": "text/event-stream" }),
    });
    if (!response.ok) {
      const raw = await response.text();
      let detail = raw;
      try { const parsed = JSON.parse(raw); detail = typeof parsed.detail === "string" ? parsed.detail : raw; } catch { /* plain response */ }
      throw new Error("Request failed (" + response.status + "): " + detail.slice(0, 500));
    }
    return await readChatEvents(response, onEvent);
  } catch (error) {
    if (timedOut) throw new Error("Assistant stream timed out. You can retry or use available evidence.");
    if (controller.signal.aborted) throw new DOMException("Request cancelled", "AbortError");
    throw error;
  } finally {
    clearTimeout(timer);
    controller.abort();
    signal?.removeEventListener("abort", abort);
  }
}

// Local operator credential is passed per request and never saved to browser storage.
export const getDiagnosticReviews = (id, token, signal) =>
  request("/incidents/" + encodeURIComponent(id) + "/reviews", {headers:{Authorization:"Bearer "+token},signal});
export const submitDiagnosticReview = (id, actionId, decision, reason, token, signal) =>
  request("/incidents/" + encodeURIComponent(id) + "/reviews", { ...json("POST",{action_id:actionId,decision,reason},signal),headers:{"Content-Type":"application/json",Authorization:"Bearer "+token} });

export const getAccessSession = () => request("/api/access/session");
export const cancelIncident = (id) => request("/incidents/"+encodeURIComponent(id)+"/cancel",{method:"POST"});
export const getJobAudit = (id) => request("/incidents/"+encodeURIComponent(id)+"/audit");

export const listIncidents = (signal) => request("/incidents",{signal});
