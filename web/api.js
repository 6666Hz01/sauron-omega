// Same-origin API client. The owner token is sent only to /api/auth/login and
// is never stored in JavaScript; the server returns an HttpOnly cookie.

export class ApiError extends Error {
  constructor(status, code, message) {
    super(message || `HTTP ${status}`);
    this.name = "ApiError";
    this.status = status;
    this.code = code || "http_error";
  }
}

async function request(path, { method = "GET", body, headers = {} } = {}) {
  const options = {
    method,
    credentials: "same-origin",
    headers: { Accept: "application/json", ...headers },
  };
  if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  if (method !== "GET" && method !== "HEAD") {
    options.headers["X-Sauron-Request"] = "1";
  }
  const response = await fetch(path, options);
  const text = await response.text();
  let data = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = { raw: text };
    }
  }
  if (!response.ok) {
    const error = data && data.error ? data.error : {};
    throw new ApiError(
      response.status,
      error.code,
      error.message || `Request failed with HTTP ${response.status}`,
    );
  }
  return data || {};
}

function query(params) {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== "") {
      search.set(key, String(value));
    }
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}

export const api = {
  health: () => request("/api/health"),
  session: () => request("/api/auth/session"),
  login: (token) => request("/api/auth/login", { method: "POST", body: { token } }),
  logout: () => request("/api/auth/logout", { method: "POST", body: {} }),
  system: () => request("/api/system"),
  missions: (params = {}) => request(`/api/missions${query(params)}`),
  mission: (id) => request(`/api/missions/${encodeURIComponent(id)}`),
  submit: (body) => request("/api/missions", { method: "POST", body }),
  approve: (id) =>
    request(`/api/missions/${encodeURIComponent(id)}/approve`, {
      method: "POST",
      body: {},
    }),
  cancel: (id, reason = "cancelled by owner") =>
    request(`/api/missions/${encodeURIComponent(id)}/cancel`, {
      method: "POST",
      body: { reason },
    }),
  plan: (body) => request("/api/plans", { method: "POST", body }),
  runEngine: (cycles = 3) =>
    request("/api/engine/run", { method: "POST", body: { cycles } }),
  agents: () => request("/api/agents"),
  alerts: () => request("/api/alerts"),
  governance: () => request("/api/governance"),
  knowledge: (q = "") => request(`/api/knowledge${query({ q })}`),
  research: () => request("/api/research"),
  councils: () => request("/api/councils"),
  submitCouncil: (objective) =>
    request("/api/councils", { method: "POST", body: { objective } }),
  chatStatus: () => request("/api/chat/status"),
  chat: (message) => request("/api/chat", { method: "POST", body: { message } }),
  jarvis: (message) => request("/api/jarvis", { method: "POST", body: { message } }),
  development: () => request("/api/development"),
  evolution: () => request("/api/evolution"),
  config: () => request("/api/config"),
  capabilities: () => request("/api/capabilities"),
  settings: () => request("/api/settings"),
  saveSettings: (values) =>
    request("/api/settings", { method: "POST", body: { values } }),
  events: (limit = 30) => request(`/api/events${query({ limit })}`),
  evidence: (id) => request(`/api/evidence/${encodeURIComponent(id)}`),
};
