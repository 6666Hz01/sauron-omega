import { api, ApiError } from "./api.js";
import {
  escapeHtml,
  formatNumber,
  formatRelative,
  formatTime,
  initials,
  isTerminal,
  kindLabel,
  parseCouncil,
  parseRoute,
  routeHash,
  safeUrl,
  severityTone,
  statusLabel,
  statusTone,
  truncate,
  VIEW_META,
} from "./lib.js";

const h = escapeHtml;
const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

const ICONS = {
  command: '<circle cx="12" cy="12" r="8"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3"/><circle cx="12" cy="12" r="2.5"/>',
  agents: '<circle cx="7" cy="7" r="2.5"/><circle cx="17" cy="7" r="2.5"/><circle cx="12" cy="17" r="2.5"/><path d="M9.2 8.6 11 15M14.8 8.6 13 15M9.5 7h5"/>',
  missions: '<circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="3"/><path d="M12 2v4M12 18v4M2 12h4M18 12h4"/>',
  intel: '<path d="M4 5h16v11H9l-5 4z"/><path d="M8 9h8M8 12h5"/>',
  more: '<rect x="4" y="4" width="6" height="6" rx="1.5"/><rect x="14" y="4" width="6" height="6" rx="1.5"/><rect x="4" y="14" width="6" height="6" rx="1.5"/><rect x="14" y="14" width="6" height="6" rx="1.5"/>',
  council: '<circle cx="8" cy="9" r="3"/><circle cx="16" cy="9" r="3"/><path d="M3 20c0-3 2.2-5 5-5s5 2 5 5M11 20c0-3 2.2-5 5-5s5 2 5 5"/>',
  research: '<path d="M9 3h6M10 3v6l-5 9a2 2 0 0 0 1.8 3h10.4a2 2 0 0 0 1.8-3l-5-9V3"/><path d="M8 14h8"/>',
  development: '<path d="m8 8-4 4 4 4M16 8l4 4-4 4M13 5l-2 14"/>',
  knowledge: '<path d="M4 5a2 2 0 0 1 2-2h12v18H6a2 2 0 0 1-2-2z"/><path d="M8 3v18M11 8h4M11 12h4"/>',
  evolution: '<path d="M20 7v5h-5M4 17v-5h5"/><path d="M6.1 8A7 7 0 0 1 19 10M17.9 16A7 7 0 0 1 5 14"/>',
  governance: '<path d="M12 3 20 6v5c0 5-3.4 8.5-8 10-4.6-1.5-8-5-8-10V6z"/><path d="m9 12 2 2 4-4"/>',
  settings: '<circle cx="12" cy="12" r="3"/><path d="M19 12a7 7 0 0 0-.1-1l2-1.5-2-3.4-2.3 1a7 7 0 0 0-1.7-1L14.5 3h-5l-.4 2.6a7 7 0 0 0-1.7 1l-2.3-1-2 3.4L5.1 11a7 7 0 0 0 0 2l-2 1.5 2 3.4 2.3-1a7 7 0 0 0 1.7 1l.4 2.6h5l.4-2.6a7 7 0 0 0 1.7-1l2.3 1 2-3.4-2-1.5a7 7 0 0 0 .1-1z"/>',
  refresh: '<path d="M20 12a8 8 0 1 1-2.3-5.7"/><path d="M20 4v5h-5"/>',
  logout: '<path d="M10 4H5v16h5"/><path d="M14 8l4 4-4 4M18 12H9"/>',
  close: '<path d="M6 6l12 12M18 6 6 18"/>',
  alert: '<path d="M12 3 2.5 20h19z"/><path d="M12 9v5M12 17h.01"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="m16.5 16.5 4 4"/>',
  install: '<path d="M12 3v12M7 10l5 5 5-5"/><path d="M5 21h14"/>',
  send: '<path d="M4 12 21 4l-7 17-3-7z"/>',
  check: '<path d="m5 12 4 4 10-10"/>',
  play: '<path d="m8 5 11 7-11 7z"/>',
  lock: '<rect x="5" y="10" width="14" height="10" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3"/>',
  dot: '<circle cx="12" cy="12" r="3"/>',
};

function icon(name) {
  return `<svg viewBox="0 0 24 24" aria-hidden="true">${ICONS[name] || ICONS.dot}</svg>`;
}

const state = {
  session: null,
  system: null,
  route: parseRoute(location.hash),
  stream: null,
  streamStatus: "connecting",
  refreshTimer: null,
  refreshTicks: 0,
  rendering: false,
  installPrompt: null,
  chat: loadJson("sauron.chat", []),
  lastAlertKey: localStorage.getItem("sauron.lastAlert") || "",
};

function loadJson(key, fallback) {
  try {
    const raw = localStorage.getItem(key);
    return raw ? JSON.parse(raw) : fallback;
  } catch {
    return fallback;
  }
}

function saveJson(key, value) {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // Storage can be unavailable in private mode; the app still works.
  }
}

function setConnection(tone, label) {
  const pill = $("#connection-pill");
  if (!pill) return;
  pill.className = `pill pill--${tone}`;
  pill.textContent = label;
  const transport = document.getElementById("transport-status");
  if (transport) transport.textContent = label.toLowerCase();
}

function toast(message, tone = "") {
  const region = $("#toast-region");
  if (!region) return;
  const item = document.createElement("div");
  item.className = `toast${tone ? ` toast--${tone}` : ""}`;
  item.textContent = message;
  region.appendChild(item);
  setTimeout(() => item.remove(), 4500);
}

function setLoginMessage(message, isError = true) {
  const node = $("#login-message");
  if (!node) return;
  node.textContent = message || "";
  node.style.color = isError ? "var(--red)" : "var(--teal)";
}

function stopRefresh() {
  if (state.refreshTimer) {
    clearInterval(state.refreshTimer);
    state.refreshTimer = null;
  }
}

function showLogin(message = "") {
  $("#shell").hidden = true;
  $("#login-screen").hidden = false;
  setLoginMessage(message);
  closeStream();
  stopRefresh();
  const input = $("#login-token");
  if (input && !input.disabled) input.focus();
}

async function enterApp() {
  $("#login-screen").hidden = true;
  $("#shell").hidden = false;
  state.route = parseRoute(location.hash);
  await renderCurrent();
  if ($("#shell").hidden) return;
  connectStream();
  startRefresh();
}

async function checkSession() {
  try {
    const session = await api.session();
    state.session = session;
    if (session.authenticated) {
      await enterApp();
      return;
    }
    if (!session.configured) {
      setLoginMessage(
        "Server authentication is not configured. Set SAURON_API_TOKEN and restart.",
      );
      $("#login-submit").disabled = true;
      $("#login-token").disabled = true;
    } else {
      setLoginMessage("");
      $("#login-submit").disabled = false;
      $("#login-token").disabled = false;
    }
    showLogin();
  } catch (error) {
    showLogin(
      error instanceof ApiError && error.status === 503
        ? "Server authentication is not configured. Set SAURON_API_TOKEN and restart."
        : "Cannot reach the SAURON API. Check that the server is running.",
    );
    setConnection("bad", "Offline");
  }
}

async function login(event) {
  event.preventDefault();
  const input = $("#login-token");
  const button = $("#login-submit");
  const token = input.value.trim();
  if (token.length < 16) {
    setLoginMessage("The owner token must be at least 16 characters.");
    return;
  }
  button.disabled = true;
  button.innerHTML = '<span class="spinner"></span> Verifying';
  setLoginMessage("Verifying owner token…", false);
  try {
    await api.login(token);
    input.value = "";
    state.session = await api.session();
    setLoginMessage("");
    await enterApp();
    toast("Owner session established.", "ok");
  } catch (error) {
    setLoginMessage(
      error instanceof ApiError ? error.message : "Login failed. Try again.",
    );
  } finally {
    button.disabled = false;
    button.textContent = "Unlock command center";
  }
}

async function logout() {
  try {
    await api.logout();
  } catch {
    // Clearing the client state is enough if the server is unreachable.
  }
  state.session = null;
  state.system = null;
  showLogin("Session locked.");
}

function openSheet() {
  $("#more-sheet").hidden = false;
  const first = $("#more-sheet .more-item");
  if (first) first.focus();
}

function closeSheet() {
  $("#more-sheet").hidden = true;
}

function openModal(title, bodyHtml) {
  $("#modal-title").textContent = title;
  $("#modal-body").innerHTML = bodyHtml;
  $("#modal").hidden = false;
  $("#modal-body").scrollTop = 0;
  const close = $("#modal [data-close-modal]");
  if (close) close.focus();
}

function closeModal() {
  $("#modal").hidden = true;
  $("#modal-body").innerHTML = "";
}

function navigate(view, params = {}) {
  if (view === "more") {
    openSheet();
    return;
  }
  const next = routeHash(view, params);
  if (location.hash === next) {
    state.route = parseRoute(next);
    renderCurrent();
  } else {
    location.hash = next;
  }
}

function onRouteChange() {
  state.route = parseRoute(location.hash);
  closeSheet();
  closeModal();
  renderCurrent();
}

function updateNav(view) {
  const active = ["command", "agents", "missions", "intel"].includes(view)
    ? view
    : "more";
  $$(".nav-item").forEach((item) => {
    item.classList.toggle("is-active", item.dataset.view === active);
  });
}

async function renderCurrent() {
  if (state.rendering) return;
  state.rendering = true;
  const root = $("#view-root");
  const { view, params } = state.route;
  updateNav(view);
  root.innerHTML = '<div class="loading-card"><div class="skeleton skeleton--title"></div><div class="skeleton"></div><div class="skeleton"></div></div>';
  try {
    if (!state.session || !state.session.authenticated) {
      showLogin();
      return;
    }
    switch (view) {
      case "command":
        await renderCommand();
        break;
      case "agents":
        await renderAgents();
        break;
      case "missions":
        await renderMissions(params);
        break;
      case "intel":
        await renderIntel();
        break;
      case "councils":
        await renderCouncils();
        break;
      case "research":
        await renderResearch();
        break;
      case "development":
        await renderDevelopment();
        break;
      case "knowledge":
        await renderKnowledge(params.q || "");
        break;
      case "evolution":
        await renderEvolution();
        break;
      case "governance":
        await renderGovernance();
        break;
      case "settings":
        await renderSettings();
        break;
      default:
        navigate("command");
    }
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) {
      showLogin("Session expired. Unlock again.");
      return;
    }
    root.innerHTML = errorPanel(error);
  } finally {
    state.rendering = false;
  }
}

function pageHead(title, subtitle, actions = "") {
  return `<div class="page-head">
    <div>
      <p class="eyebrow">SAURON OMEGA</p>
      <h1>${h(title)}</h1>
      <p>${h(subtitle)}</p>
    </div>
    <div class="button-row">${actions}</div>
  </div>`;
}

function chip(label, tone = "neutral") {
  return `<span class="chip${tone !== "neutral" ? ` chip--${tone}` : ""}">${h(label)}</span>`;
}

function statusChip(status) {
  return chip(statusLabel(status), statusTone(status));
}

function emptyState(title, text) {
  return `<div class="empty"><strong>${h(title)}</strong>${h(text)}</div>`;
}

function banner(text, tone = "info", title = "") {
  return `<div class="banner banner--${tone}">
    <span class="banner__icon">${icon("alert")}</span>
    <div>${title ? `<strong>${h(title)}</strong> ` : ""}${h(text)}</div>
  </div>`;
}

function errorPanel(error) {
  const message = error instanceof ApiError ? error.message : String(error);
  return `${banner(message, "bad", "Request failed")}
    <button class="button" type="button" data-action="retry">Try again</button>`;
}

function missionCard(mission) {
  const approval =
    mission.requires_approval && !mission.approved
      ? chip("approval required", "gold")
      : mission.requires_approval
        ? chip("approved", "ok")
        : "";
  return `<button class="mission-card" type="button" data-action="open-mission" data-id="${mission.id}">
    <div class="mission-card__head">
      <span class="mission-card__title">${h(truncate(mission.text, 140))}</span>
      ${statusChip(mission.status)}
    </div>
    <div class="mission-card__meta">
      <span>${h(kindLabel(mission.kind))}</span>
      <span>#${mission.id}</span>
      <span>${h(formatRelative(mission.created_at))}</span>
      ${approval}
      ${mission.worker_id ? `<span>worker ${h(mission.worker_id)}</span>` : ""}
    </div>
    ${mission.error ? `<div class="mission-card__error">${h(truncate(mission.error, 180))}</div>` : ""}
  </button>`;
}

function alertItem(alert) {
  return `<div class="alert-item alert-item--${severityTone(alert.level)}">
    <div class="alert-item__head">
      <span class="alert-item__title">${h(alert.title)}</span>
      <span class="chip chip--${severityTone(alert.level)}">${h(alert.level)}</span>
    </div>
    <div class="alert-item__detail">${h(alert.detail)}</div>
    <div class="mission-card__meta"><span>mission #${alert.mission_id}</span><span>${h(formatRelative(alert.created_at))}</span></div>
  </div>`;
}

function knowledgeItem(row) {
  const source = safeUrl(row.source);
  return `<div class="knowledge-item">
    <div class="knowledge-item__head">
      <div>
        <strong>${h(truncate(row.mission_text || "Evidence", 120))}</strong>
        <div class="mission-card__meta">
          <span>mission #${row.mission_id}</span>
          <span>${h(kindLabel(row.kind))}</span>
          <span>${h(row.source_type)}</span>
          <span>${h(formatRelative(row.observed_at))}</span>
        </div>
      </div>
      ${statusChip(row.mission_status)}
    </div>
    <div class="knowledge-item__text">${h(truncate(row.content, 360))}</div>
    <div class="mission-card__meta" style="margin-top:8px">
      ${source ? `<a href="${h(source)}" target="_blank" rel="noreferrer noopener">source</a>` : `<span class="hash">${h(truncate(row.source, 70))}</span>`}
      <span class="hash">${h(truncate(row.content_hash, 26))}</span>
      <button class="button button--small button--ghost" type="button" data-action="open-mission" data-id="${row.mission_id}">Inspect</button>
    </div>
  </div>`;
}

function eventItem(event) {
  return `<div class="timeline__item">
    <span class="timeline__dot"></span>
    <div class="timeline__body">
      <strong>${h(event.event)}</strong>
      <div class="mission-card__meta"><span>${h(formatTime(event.created_at))}</span><span>mission #${event.mission_id}</span></div>
      ${event.detail ? `<div class="alert-item__detail">${h(truncate(event.detail, 220))}</div>` : ""}
    </div>
  </div>`;
}

async function renderCommand() {
  const [system, missions, alerts] = await Promise.all([
    api.system(),
    api.missions({ limit: 8 }),
    api.alerts(),
  ]);
  state.system = system;
  const counts = system.counts || {};
  const byState = counts.by_state || {};
  const active = (byState.running || 0) + (byState.pending || 0);
  const provider = system.provider || {};
  const auth = system.auth || {};
  const autonomy = system.autonomy || {};
  const autonomyRuntime = autonomy.runtime || {};
  const root = $("#view-root");
  root.innerHTML = `
    ${pageHead(
      "Command Center",
      "Live system health, mission flow and alerts.",
      `<button class="button button--small" type="button" data-action="run-queue">${icon("play")} Run queue</button>`,
    )}
    <div class="stat-grid">
      <div class="stat stat--gold"><span class="stat__label">Verified distinct</span><span class="stat__value" id="stat-verified">${formatNumber(counts.verified_distinct)}</span><span class="stat__hint">external sources</span></div>
      <div class="stat stat--teal"><span class="stat__label">Active queue</span><span class="stat__value" id="stat-active">${formatNumber(active)}</span><span class="stat__hint">pending + running</span></div>
      <div class="stat stat--red"><span class="stat__label">Alerts</span><span class="stat__value" id="stat-alerts">${formatNumber(alerts.count)}</span><span class="stat__hint">failed, blocked, stalled</span></div>
      <div class="stat"><span class="stat__label">Evidence entries</span><span class="stat__value" id="stat-evidence">${formatNumber(counts.evidence_entries)}</span><span class="stat__hint">hash-chained</span></div>
    </div>
    <div class="grid grid--two">
      <section class="card card--accent">
        <div class="card__head"><h2>System health</h2>${chip(system.backend, "gold")}</div>
        <div class="detail-grid">
          <div><dt>Backend</dt><dd>${h(system.backend)}${system.d1_configured ? " · D1 configured" : " · D1 not configured"}</dd></div>
          <div><dt>Provider</dt><dd>${h(provider.name)}${provider.configured ? ` · ${h(provider.model || "ready")}` : " · deterministic only"}</dd></div>
          <div><dt>Auth</dt><dd>${auth.configured ? "owner session" : "not configured"}</dd></div>
          <div><dt>Autonomy</dt><dd>${autonomy.enabled ? `every ${h(autonomy.interval_seconds)}s · ${h(autonomyRuntime.runs || 0)} runs` : "manual queue only"}</dd></div>
          <div><dt>Transport</dt><dd id="transport-status">${h(state.streamStatus)}</dd></div>
          <div><dt>Lease</dt><dd>${h(system.limits.lease_seconds)}s</dd></div>
          <div><dt>Version</dt><dd>${h(system.version)}</dd></div>
        </div>
      </section>
      <section class="card">
        <div class="card__head"><h2>Alerts</h2><span class="chip">${formatNumber(alerts.count)}</span></div>
        <div class="alert-list">
          ${alerts.alerts.length ? alerts.alerts.map(alertItem).join("") : emptyState("No alerts", "Failed, blocked and stalled missions appear here.")}
        </div>
      </section>
    </div>
    <section class="card" style="margin-top:12px">
      <div class="card__head"><h2>Recent missions</h2><button class="button button--small button--ghost" type="button" data-action="go-missions">Open Mission Control</button></div>
      <div class="mission-list">
        ${missions.missions.length ? missions.missions.map(missionCard).join("") : emptyState("No missions yet", "Submit a mission from Mission Control.")}
      </div>
    </section>
    <section class="card" style="margin-top:12px">
      <div class="card__head"><h2>Operational boundary</h2></div>
      <div class="banner banner--info">
        <span class="banner__icon">${icon("lock")}</span>
        <div>Owner approval is required for consequential actions. Financial actions are never executed autonomously. GitHub Actions is a scheduler, not a 24/7 server.</div>
      </div>
    </section>`;
}

async function renderAgents() {
  const data = await api.agents();
  const byId = Object.fromEntries(data.agents.map((agent) => [agent.id, agent]));
  const root = $("#view-root");
  root.innerHTML = `
    ${pageHead("Agent Network", "Built-in workers and governance roles. No simulated agents.")}
    ${banner(data.note, "info")}
    ${data.teams
      .map((team) => {
        const members = team.agents.map((id) => byId[id]).filter(Boolean);
        return `<section class="team-block">
          <div class="team-block__head"><h3>${h(team.name)}</h3><span class="chip">${members.length} roles</span></div>
          <div class="grid grid--two">
            ${members
              .map((agent) => {
                const tone =
                  agent.status === "ready" ? "ok" : agent.status === "degraded" ? "warn" : "bad";
                const metrics = agent.metrics || {};
                return `<article class="agent-card">
                  <div class="agent-card__head">
                    <span class="agent-avatar">${h(initials(agent.name))}</span>
                    <div>
                      <div class="agent-card__name">${h(agent.name)}</div>
                      <div class="agent-card__role">${h(agent.role)}</div>
                    </div>
                    <span class="chip chip--${tone}" style="margin-left:auto">${h(agent.status)}</span>
                  </div>
                  ${agent.status_reason ? `<div class="hint">${h(agent.status_reason)}</div>` : ""}
                  <div class="agent-card__caps">${(agent.capabilities || []).map((cap) => chip(cap)).join("")}</div>
                  <div class="metric-row">
                    <div class="metric"><strong>${formatNumber(metrics.pending)}</strong><small>pending</small></div>
                    <div class="metric"><strong>${formatNumber(metrics.running)}</strong><small>running</small></div>
                    <div class="metric"><strong>${formatNumber(metrics.failed)}</strong><small>failed</small></div>
                    <div class="metric"><strong>${formatNumber(metrics.verified)}</strong><small>verified</small></div>
                  </div>
                  <div class="mission-card__meta">
                    ${agent.external_evidence ? chip("external evidence", "info") : chip("deterministic", "neutral")}
                    ${agent.inline ? chip("inline governance") : chip("mission worker", "gold")}
                    ${metrics.last_activity ? `<span>last ${h(formatRelative(metrics.last_activity))}</span>` : ""}
                  </div>
                </article>`;
              })
              .join("")}
          </div>
        </section>`;
      })
      .join("")}`;
}

async function renderMissions(params = {}) {
  const status = params.status || "all";
  const kind = params.kind || "all";
  const [data, config] = await Promise.all([
    api.missions({
      limit: 50,
      status: status === "all" ? "" : status,
      kind: kind === "all" ? "" : kind,
    }),
    api.config(),
  ]);
  const kinds = config.allowed_kinds || [];
  const statuses = ["all", "pending", "running", "verified", "no_change", "blocked", "failed", "rejected"];
  const root = $("#view-root");
  root.innerHTML = `
    ${pageHead(
      "Mission Control",
      "Submit work, inspect evidence and run a bounded queue cycle.",
      `<button class="button button--small" type="button" data-action="run-queue">${icon("play")} Run queue</button>`,
    )}
    <div class="grid grid--two">
      <section class="card card--accent">
        <div class="card__head"><h2>New mission</h2></div>
        <form id="mission-form" class="form">
          <div class="field-row">
            <div class="field">
              <label for="mission-kind">Kind</label>
              <select id="mission-kind" name="kind">
                ${kinds.map((item) => `<option value="${h(item)}">${h(kindLabel(item))}</option>`).join("")}
              </select>
            </div>
            <div class="field">
              <label for="mission-priority">Priority</label>
              <input id="mission-priority" name="priority" type="number" min="-100" max="100" value="0">
            </div>
          </div>
          <div class="field">
            <label for="mission-text">Mission</label>
            <textarea id="mission-text" name="text" maxlength="4000" required placeholder="Describe the objective. For http_probe, the URL is supplied below."></textarea>
          </div>
          <div class="field" id="probe-url-field" hidden>
            <label for="mission-url">Target URL</label>
            <input id="mission-url" name="url" type="url" inputmode="url" placeholder="https://example.com/data.json">
            <span class="hint">GET only. Private/loopback addresses are blocked unless the server allows them.</span>
          </div>
          <div class="field-row">
            <div class="field">
              <label for="mission-attempts">Max attempts</label>
              <input id="mission-attempts" name="max_attempts" type="number" min="1" max="10" value="3">
            </div>
            <div class="field">
              <label for="mission-dedupe">Dedupe key</label>
              <input id="mission-dedupe" name="dedupe_key" type="text" maxlength="128" placeholder="optional idempotency key">
            </div>
          </div>
          <button class="button button--primary" type="submit">${icon("send")} Submit mission</button>
          <p class="hint">Consequential kinds require owner approval. Financial kinds are rejected by policy.</p>
        </form>
      </section>
      <section class="card">
        <div class="card__head"><h2>Filters</h2></div>
        <div class="button-row" style="margin-bottom:10px">
          ${statuses.map((item) => `<button class="button button--small${item === status ? " button--primary" : ""}" type="button" data-action="filter-missions" data-status="${item}" data-kind="${h(kind)}">${h(item === "all" ? "all status" : statusLabel(item))}</button>`).join("")}
        </div>
        <div class="field">
          <label for="mission-kind-filter">Kind filter</label>
          <select id="mission-kind-filter">
            <option value="all"${kind === "all" ? " selected" : ""}>All kinds</option>
            ${kinds.map((item) => `<option value="${h(item)}"${kind === item ? " selected" : ""}>${h(kindLabel(item))}</option>`).join("")}
          </select>
        </div>
        <div class="banner banner--info" style="margin-top:12px">
          <span class="banner__icon">${icon("lock")}</span>
          <div>Mission text, evidence and errors are redacted for credentials before storage and display.</div>
        </div>
      </section>
    </div>
    <section class="card" style="margin-top:12px">
      <div class="card__head"><h2>Plan composer</h2><span class="chip">owner-defined</span></div>
      <form id="plan-form" class="form">
        <div class="field">
          <label for="plan-goal">Goal</label>
          <textarea id="plan-goal" maxlength="4000" required placeholder="Describe the outcome. With a model provider configured, steps can be proposed automatically."></textarea>
        </div>
        <div class="field">
          <label for="plan-steps">Steps (JSON, optional)</label>
          <textarea id="plan-steps" placeholder='[{"text":"check a public source","kind":"http_probe","payload":{"url":"https://example.com"}}]'></textarea>
          <span class="hint">Leave empty only when a model provider is configured. Every step is validated before it becomes a mission.</span>
        </div>
        <label class="hint"><input id="plan-auto" type="checkbox" checked> Run the plan immediately after creating it</label>
        <button class="button button--primary" type="submit">${icon("send")} Create plan</button>
      </form>
    </section>
    <section class="card" style="margin-top:12px">
      <div class="card__head"><h2>Missions</h2><span class="chip">${formatNumber(data.missions.length)} shown</span></div>
      <div class="mission-list">
        ${data.missions.length ? data.missions.map(missionCard).join("") : emptyState("No missions match", "Change the filter or submit a new mission.")}
      </div>
    </section>`;
  const kindSelect = $("#mission-kind");
  const kindFilter = $("#mission-kind-filter");
  const syncProbe = () => {
    const field = $("#probe-url-field");
    if (field) field.hidden = kindSelect.value !== "http_probe";
  };
  kindSelect.addEventListener("change", syncProbe);
  syncProbe();
  if (kindFilter) {
    kindFilter.addEventListener("change", () => {
      navigate("missions", {
        status: status === "all" ? "" : status,
        kind: kindFilter.value === "all" ? "" : kindFilter.value,
      });
    });
  }
}

async function renderIntel() {
  const status = await api.chatStatus();
  const root = $("#view-root");
  root.innerHTML = `
    ${pageHead(
      "Central Intelligence",
      "Strategy conversation with the configured model. Chat is ephemeral.",
      `<button class="button button--small button--ghost" type="button" data-action="clear-chat">Clear transcript</button>`,
    )}
    ${status.available ? banner(`Provider: ${status.provider}. Answers are model output, not verified external evidence.`, "info") : banner(status.reason, "warn", "Chat unavailable")}
    <section class="card">
      <div class="chat">
        <div class="chat__log" id="chat-log">
          ${state.chat.length ? state.chat.map(chatBubble).join("") : '<div class="bubble bubble--system">No conversation yet. Ask for a plan, a critique, or an architecture decision.</div>'}
        </div>
        <form id="chat-form" class="chat__compose">
          <textarea id="chat-input" name="message" maxlength="4000" placeholder="Message Central Intelligence…" ${status.available ? "" : "disabled"}></textarea>
          <button class="button button--primary" type="submit" ${status.available ? "" : "disabled"}>${icon("send")} Send</button>
        </form>
        <div class="button-row">
          <button class="button button--small" type="button" data-action="save-chat" ${status.available ? "" : "disabled"}>Save last answer as mission</button>
          <span class="hint">Chat is not stored on the server. Save verified work as a mission.</span>
        </div>
      </div>
    </section>`;
  const log = $("#chat-log");
  if (log) log.scrollTop = log.scrollHeight;
}

function chatBubble(message) {
  const role = message.role === "user" ? "user" : message.role === "system" ? "system" : "assistant";
  return `<div class="bubble bubble--${role}">${h(message.text)}</div>`;
}

async function sendChat(event) {
  event.preventDefault();
  const input = $("#chat-input");
  const text = input.value.trim();
  if (!text) return;
  state.chat.push({ role: "user", text, ts: Date.now() });
  saveJson("sauron.chat", state.chat.slice(-40));
  input.value = "";
  await renderIntel();
  try {
    const result = await api.chat(text);
    state.chat.push({ role: "assistant", text: result.answer, ts: Date.now() });
  } catch (error) {
    state.chat.push({
      role: "system",
      text: error instanceof ApiError ? error.message : "Chat failed.",
      ts: Date.now(),
    });
  }
  saveJson("sauron.chat", state.chat.slice(-40));
  await renderIntel();
}

async function saveChatAsMission() {
  const last = [...state.chat].reverse().find((item) => item.role === "assistant");
  if (!last) {
    toast("No assistant answer to save.", "bad");
    return;
  }
  try {
    await api.submit({
      text: `Save this model answer as a mission artifact:\n\n${last.text}`,
      kind: "ai_answer",
      max_attempts: 2,
    });
    toast("Saved as an ai_answer mission.", "ok");
  } catch (error) {
    toast(error instanceof ApiError ? error.message : "Could not save.", "bad");
  }
}

async function renderCouncils() {
  const data = await api.councils();
  const root = $("#view-root");
  root.innerHTML = `
    ${pageHead("Councils", "Analyst, critic and synthesizer passes over one objective.")}
    ${data.available ? banner(`Provider: ${data.provider}. ${data.note}`, "info") : banner(data.reason, "warn", "Council unavailable")}
    <section class="card card--accent">
      <div class="card__head"><h2>Convene a council</h2></div>
      <form id="council-form" class="form">
        <div class="field">
          <label for="council-objective">Objective</label>
          <textarea id="council-objective" maxlength="4000" required placeholder="What should the council evaluate?" ${data.available ? "" : "disabled"}></textarea>
        </div>
        <button class="button button--primary" type="submit" ${data.available ? "" : "disabled"}>Queue council mission</button>
        <p class="hint">The council runs as a persisted mission. Use “Run queue” to execute it when a provider is configured.</p>
      </form>
    </section>
    <section class="card" style="margin-top:12px">
      <div class="card__head"><h2>Sessions</h2><span class="chip">${formatNumber(data.sessions.length)}</span></div>
      <div class="mission-list">
        ${data.sessions.length ? data.sessions.map(missionCard).join("") : emptyState("No council sessions", "Queue an objective to create one.")}
      </div>
    </section>`;
}

async function renderResearch() {
  const data = await api.research();
  const root = $("#view-root");
  root.innerHTML = `
    ${pageHead("Research Laboratory", "Real external GET probes and their evidence.")}
    ${banner(data.note, "info")}
    <section class="card card--accent">
      <div class="card__head"><h2>New probe</h2></div>
      <form id="probe-form" class="form">
        <div class="field">
          <label for="probe-url">Public URL</label>
          <input id="probe-url" name="url" type="url" inputmode="url" required placeholder="https://example.com/data.json">
        </div>
        <div class="field">
          <label for="probe-text">Research note</label>
          <input id="probe-text" name="text" maxlength="4000" value="Probe external source">
        </div>
        <button class="button button--primary" type="submit">${icon("search")} Queue probe</button>
      </form>
    </section>
    <div class="grid grid--two" style="margin-top:12px">
      <section class="card">
        <div class="card__head"><h2>Probe missions</h2></div>
        <div class="mission-list">
          ${data.missions.length ? data.missions.map(missionCard).join("") : emptyState("No probes", "Queue a probe to collect external evidence.")}
        </div>
      </section>
      <section class="card">
        <div class="card__head"><h2>External evidence</h2></div>
        <div class="knowledge-list">
          ${data.evidence.length ? data.evidence.map(knowledgeItem).join("") : emptyState("No external evidence", "Evidence appears after a successful probe is verified.")}
        </div>
      </section>
    </div>`;
}

async function renderDevelopment() {
  const data = await api.development();
  const root = $("#view-root");
  root.innerHTML = `
    ${pageHead("Development Laboratory", "Code tasks and test results.")}
    ${banner(data.reason, "warn", "Not connected")}
    <div class="grid grid--two">
      <section class="card">
        <div class="card__head"><h2>Required capabilities</h2></div>
        <div class="agent-card__caps">${data.required_capabilities.map((item) => chip(item, "warn")).join("")}</div>
        <p class="hint" style="margin-top:10px">${h(data.note)}</p>
      </section>
      <section class="card">
        <div class="card__head"><h2>Self-tests</h2></div>
        <div class="mission-list">
          ${data.self_tests.length ? data.self_tests.map(missionCard).join("") : emptyState("No self-tests", "Submit an echo mission from Mission Control.")}
        </div>
      </section>
    </div>`;
}

async function renderKnowledge(query) {
  const data = await api.knowledge(query);
  const root = $("#view-root");
  root.innerHTML = `
    ${pageHead("Knowledge & Memory", "Verified evidence and no_change observations.")}
    <section class="card">
      <form id="knowledge-form" class="form">
        <div class="field">
          <label for="knowledge-query">Search evidence</label>
          <input id="knowledge-query" name="q" type="search" value="${h(query)}" placeholder="Search mission text, source or content">
        </div>
        <button class="button" type="submit">${icon("search")} Search</button>
      </form>
      ${banner(data.note, "info")}
      <div class="knowledge-list">
        ${data.results.length ? data.results.map(knowledgeItem).join("") : emptyState("No verified evidence", query ? "No results for this query." : "Run and verify a mission first.")}
      </div>
    </section>`;
}

async function renderEvolution() {
  const data = await api.evolution();
  const root = $("#view-root");
  root.innerHTML = `
    ${pageHead("System Evolution", "Proposed architecture changes and rollback history.")}
    ${banner(data.reason, "warn", "Not enabled")}
    <section class="card">
      <div class="card__head"><h2>Policy</h2></div>
      <p class="knowledge-item__text">${h(data.policy)}</p>
      <div class="grid grid--two" style="margin-top:12px">
        <div class="empty"><strong>No proposals</strong>No self-modification proposals exist.</div>
        <div class="empty"><strong>No rollbacks</strong>No rollback history exists.</div>
      </div>
    </section>`;
}

async function renderGovernance() {
  const data = await api.governance();
  const policies = data.policies || {};
  const root = $("#view-root");
  root.innerHTML = `
    ${pageHead("Governance & Security", "Approvals, audit trail and operational boundaries.")}
    <div class="grid grid--two">
      <section class="card card--accent">
        <div class="card__head"><h2>Policies</h2></div>
        <div class="detail-grid">
          <div><dt>Autonomous money</dt><dd>${policies.autonomous_money_movement ? "enabled" : "blocked"}</dd></div>
          <div><dt>Approval channels</dt><dd>${h(data.approval_channels.join(", ") || "none configured")}</dd></div>
          <div><dt>Consequential</dt><dd>${h(policies.consequential_kinds.join(", "))}</dd></div>
          <div><dt>Financial</dt><dd>${h(policies.financial_kinds_blocked.join(", "))}</dd></div>
        </div>
        <p class="hint" style="margin-top:10px">${h(policies.rule)}</p>
        <p class="hint" style="margin-top:8px">${h(data.secrets_policy)}</p>
      </section>
      <section class="card">
        <div class="card__head"><h2>Pending approvals</h2><span class="chip chip--gold">${formatNumber(data.pending_approvals.length)}</span></div>
        <div class="mission-list">
          ${data.pending_approvals.length
            ? data.pending_approvals
                .map(
                  (mission) => `<div class="mission-card">
                    <div class="mission-card__head"><span class="mission-card__title">${h(truncate(mission.text, 120))}</span>${statusChip(mission.status)}</div>
                    <div class="mission-card__meta"><span>${h(kindLabel(mission.kind))}</span><span>#${mission.id}</span></div>
                    <div class="button-row">
                      <button class="button button--small button--primary" type="button" data-action="approve-mission" data-id="${mission.id}">${icon("check")} Approve</button>
                      <button class="button button--small" type="button" data-action="open-mission" data-id="${mission.id}">Inspect</button>
                    </div>
                  </div>`,
                )
                .join("")
            : emptyState("No approvals waiting", "Consequential missions appear here before execution.")}
        </div>
      </section>
    </div>
    <section class="card" style="margin-top:12px">
      <div class="card__head"><h2>Audit trail</h2></div>
      <div class="timeline">
        ${data.recent_events.length ? data.recent_events.map(eventItem).join("") : emptyState("No events", "Mission lifecycle events appear here.")}
      </div>
    </section>`;
}

async function renderSettings() {
  const [config, runtime] = await Promise.all([api.config(), api.settings()]);
  const provider = config.provider || {};
  const auth = config.auth || {};
  const notifications = localStorage.getItem("sauron.notifications") || "off";
  const root = $("#view-root");
  root.innerHTML = `
    ${pageHead("Settings", "Owner configuration, runtime limits and device preferences.")}
    <div class="grid grid--two">
      <section class="card">
        <div class="card__head"><h2>Provider</h2>${chip(provider.configured ? "configured" : "deterministic", provider.configured ? "ok" : "warn")}</div>
        <div class="detail-grid">
          <div><dt>Provider</dt><dd>${h(provider.name)}</dd></div>
          <div><dt>Model</dt><dd>${h(provider.model || "—")}</dd></div>
          <div><dt>Backend</dt><dd>${h(config.backend)}</dd></div>
          <div><dt>D1 configured</dt><dd>${config.d1_configured ? "yes" : "no"}</dd></div>
          <div><dt>Owner approval</dt><dd>${config.owner_approval_configured ? "configured" : "not configured"}</dd></div>
          <div><dt>Session TTL</dt><dd>${h(auth.session_ttl_seconds)}s</dd></div>
        </div>
        <p class="hint" style="margin-top:10px">Provider and D1 secrets are server-side only. This page never receives them.</p>
      </section>
      <section class="card">
        <div class="card__head"><h2>Session</h2></div>
        <p class="knowledge-item__text">Signed in as owner. The session cookie is HttpOnly and SameSite=Strict.</p>
        <div class="button-row" style="margin-top:12px">
          <button class="button button--danger" type="button" data-action="logout">${icon("logout")} Lock session</button>
        </div>
      </section>
      <section class="card">
        <div class="card__head"><h2>Install on Android</h2></div>
        <p class="knowledge-item__text">Install this PWA from Chrome: menu → “Add to Home screen” or “Install app”. The shell works offline; live API data requires connectivity.</p>
        <div class="button-row" style="margin-top:12px">
          <button class="button button--primary" type="button" data-action="install-app" ${state.installPrompt ? "" : "disabled"}>${icon("install")} Install app</button>
        </div>
      </section>
      <section class="card">
        <div class="card__head"><h2>Notifications</h2>${chip(notifications, notifications === "on" ? "ok" : "neutral")}</div>
        <p class="knowledge-item__text">Get a local notification when a new alert appears while the app is open. No push server is used.</p>
        <div class="button-row" style="margin-top:12px">
          <button class="button" type="button" data-action="toggle-notifications">Enable alerts</button>
        </div>
      </section>
    </div>
    <section class="card" style="margin-top:12px">
      <div class="card__head"><h2>Runtime settings</h2>${chip(runtime.restart_required_after_save ? "restart to apply" : "live", "warn")}</div>
      <p class="hint">Only bounded, non-secret operational values are editable. Secrets, provider keys, D1 credentials and network-security toggles stay in environment variables.</p>
      <form id="settings-form" class="form">
        <div class="grid grid--two">
          ${(runtime.fields || []).map((field) => `
            <label class="field">
              <span>${h(field.name)}</span>
              <input name="${h(field.name)}" type="number" min="${h(field.minimum)}" max="${h(field.maximum)}" step="any" value="${h(field.override ?? field.current)}" required>
              <small class="hint">${h(field.minimum)} – ${h(field.maximum)} · ${h(field.type)}</small>
            </label>`).join("")}
        </div>
        <div class="button-row" style="margin-top:12px">
          <button class="button button--primary" type="submit">${icon("check")} Save runtime settings</button>
        </div>
      </form>
    </section>
    <section class="card" style="margin-top:12px">
      <div class="card__head"><h2>Limits</h2></div>
      <div class="detail-grid">
        ${Object.entries(config.limits || {})
          .map(([key, value]) => `<div><dt>${h(key)}</dt><dd>${h(value)}</dd></div>`)
          .join("")}
      </div>
      <p class="hint" style="margin-top:10px">Allowed mission kinds: ${h((config.allowed_kinds || []).join(", "))}</p>
    </section>`;
}

async function openMission(id) {
  try {
    const detail = await api.mission(id);
    const mission = detail.mission;
    const council = parseCouncil(mission.result);
    const evidence = detail.evidence || [];
    const body = `
      <div class="mission-card__head">
        <div>
          <div class="eyebrow">${h(kindLabel(mission.kind))} · mission #${mission.id}</div>
          <h3>${h(truncate(mission.text, 180))}</h3>
        </div>
        ${statusChip(mission.status)}
      </div>
      ${mission.error ? banner(mission.error, "bad", "Error") : ""}
      <dl class="detail-grid">
        <div><dt>Created</dt><dd>${h(formatTime(mission.created_at))}</dd></div>
        <div><dt>Updated</dt><dd>${h(formatTime(mission.updated_at))}</dd></div>
        <div><dt>Attempts</dt><dd>${mission.attempts}/${mission.max_attempts}</dd></div>
        <div><dt>Worker</dt><dd>${h(mission.worker_id || "—")}</dd></div>
        <div><dt>Result hash</dt><dd class="hash">${h(mission.result_hash || "—")}</dd></div>
        <div><dt>Approval</dt><dd>${mission.requires_approval ? (mission.approved ? `approved by ${h(mission.approved_by || "owner")}` : "required") : "not required"}</dd></div>
      </dl>
      ${mission.requires_approval && !mission.approved ? `<button class="button button--primary" type="button" data-action="approve-mission" data-id="${mission.id}">${icon("check")} Record owner approval</button>` : ""}
      ${["pending", "blocked"].includes(mission.status) ? `<button class="button button--ghost" type="button" data-action="cancel-mission" data-id="${mission.id}">${icon("close")} Cancel mission</button>` : ""}
      <div class="banner ${detail.chain_ok ? "banner--info" : "banner--bad"}">
        <span class="banner__icon">${icon(detail.chain_ok ? "check" : "alert")}</span>
        <div><strong>Evidence chain:</strong> ${h(detail.chain_ok ? "valid" : detail.chain_reason)} · ${evidence.length} entries</div>
      </div>
      ${council ? councilBlock(council) : mission.result ? `<section class="card"><div class="card__head"><h3>Result</h3></div><pre class="knowledge-item__text">${h(truncate(mission.result, 6000))}</pre></section>` : ""}
      <section>
        <div class="card__head"><h3>Evidence</h3><span class="chip">${evidence.length}</span></div>
        <div class="timeline">
          ${evidence.length
            ? evidence
                .map(
                  (entry) => `<div class="timeline__item">
                    <span class="timeline__dot"></span>
                    <div class="timeline__body">
                      <strong>seq ${entry.seq} · ${h(entry.kind)} · ${h(entry.source_type)}</strong>
                      <div class="mission-card__meta"><span>${h(formatTime(entry.observed_at))}</span><span class="hash">${h(truncate(entry.content_hash, 24))}</span></div>
                      <div class="knowledge-item__text">${h(truncate(entry.content, 1200))}</div>
                    </div>
                  </div>`,
                )
                .join("")
            : emptyState("No evidence", "This mission has not recorded evidence.")}
        </div>
      </section>
      <section>
        <div class="card__head"><h3>Lifecycle</h3></div>
        <div class="timeline">
          ${(detail.events || []).length ? detail.events.map(eventItem).join("") : emptyState("No events", "No lifecycle events recorded.")}
        </div>
      </section>`;
    openModal(`Mission #${mission.id}`, body);
  } catch (error) {
    toast(error instanceof ApiError ? error.message : "Could not load mission.", "bad");
  }
}

function councilBlock(council) {
  return `<section class="card">
    <div class="card__head"><h3>Council result</h3>${chip(council.provider || "model", "info")}</div>
    <div class="role-grid">
      ${(council.opinions || [])
        .map(
          (opinion) => `<div class="role-card"><h4>${h(opinion.role)}</h4><p>${h(truncate(opinion.text, 1800))}</p></div>`,
        )
        .join("")}
      <div class="role-card"><h4>synthesis</h4><p>${h(truncate(council.synthesis, 2400))}</p></div>
    </div>
    <p class="hint" style="margin-top:10px">${h(council.note || "Model artifact, not external evidence.")}</p>
  </section>`;
}

async function submitMission(event) {
  event.preventDefault();
  const form = event.target;
  const button = form.querySelector('button[type="submit"]');
  const kind = $("#mission-kind", form).value;
  const text = $("#mission-text", form).value.trim();
  if (!text) {
    toast("Mission text is required.", "bad");
    return;
  }
  const payload = {};
  if (kind === "http_probe") {
    const url = $("#mission-url", form).value.trim();
    if (!url) {
      toast("Target URL is required for a probe.", "bad");
      return;
    }
    payload.url = url;
  }
  const body = {
    kind,
    text,
    payload,
    priority: Number($("#mission-priority", form).value || 0),
    max_attempts: Number($("#mission-attempts", form).value || 3),
  };
  const dedupe = $("#mission-dedupe", form).value.trim();
  if (dedupe) body.dedupe_key = dedupe;
  button.disabled = true;
  try {
    const result = await api.submit(body);
    toast(result.created ? `Mission #${result.mission.id} queued.` : `Mission #${result.mission.id} already exists.`, "ok");
    await renderCurrent();
  } catch (error) {
    toast(error instanceof ApiError ? error.message : "Submission failed.", "bad");
  } finally {
    button.disabled = false;
  }
}

async function submitPlan(event) {
  event.preventDefault();
  const form = event.target;
  const button = form.querySelector('button[type="submit"]');
  const goal = $("#plan-goal", form).value.trim();
  if (!goal) {
    toast("Plan goal is required.", "bad");
    return;
  }
  const body = { goal, auto_run: $("#plan-auto", form).checked };
  const rawSteps = $("#plan-steps", form).value.trim();
  if (rawSteps) {
    try {
      body.steps = JSON.parse(rawSteps);
    } catch {
      toast("Steps must be valid JSON.", "bad");
      return;
    }
  }
  button.disabled = true;
  try {
    const result = await api.plan(body);
    toast(`Plan created: ${result.created_count} new mission(s).`, "ok");
    await renderCurrent();
  } catch (error) {
    toast(error instanceof ApiError ? error.message : "Plan creation failed.", "bad");
  } finally {
    button.disabled = false;
  }
}

async function submitProbe(event) {
  event.preventDefault();
  const form = event.target;
  const button = form.querySelector('button[type="submit"]');
  const url = $("#probe-url", form).value.trim();
  const text = $("#probe-text", form).value.trim() || "Probe external source";
  button.disabled = true;
  try {
    const result = await api.submit({
      kind: "http_probe",
      text,
      payload: { url },
      max_attempts: 2,
    });
    toast(result.created ? `Probe #${result.mission.id} queued.` : `Probe #${result.mission.id} already exists.`, "ok");
    await renderCurrent();
  } catch (error) {
    toast(error instanceof ApiError ? error.message : "Probe submission failed.", "bad");
  } finally {
    button.disabled = false;
  }
}

async function submitCouncil(event) {
  event.preventDefault();
  const form = event.target;
  const button = form.querySelector('button[type="submit"]');
  const objective = $("#council-objective", form).value.trim();
  if (!objective) return;
  button.disabled = true;
  try {
    const result = await api.submitCouncil(objective);
    toast(result.created ? `Council #${result.mission.id} queued.` : `Council #${result.mission.id} already exists.`, "ok");
    await renderCurrent();
  } catch (error) {
    toast(error instanceof ApiError ? error.message : "Council submission failed.", "bad");
  } finally {
    button.disabled = false;
  }
}

async function runQueue() {
  const buttons = $$('[data-action="run-queue"]');
  buttons.forEach((button) => {
    button.disabled = true;
  });
  try {
    const result = await api.runEngine(3);
    const states = result.reports.map((report) => report.state || report.reason).join(", ");
    toast(`Queue cycle finished: ${states || "idle"}`, "ok");
    await renderCurrent();
  } catch (error) {
    toast(error instanceof ApiError ? error.message : "Queue run failed.", "bad");
  } finally {
    buttons.forEach((button) => {
      button.disabled = false;
    });
  }
}

async function approveMission(id) {
  try {
    await api.approve(id);
    toast(`Mission #${id} approved.`, "ok");
    closeModal();
    await renderCurrent();
  } catch (error) {
    toast(error instanceof ApiError ? error.message : "Approval failed.", "bad");
  }
}

async function cancelMission(id) {
  if (!window.confirm(`Cancel mission #${id}? The lifecycle event is preserved.`)) return;
  try {
    await api.cancel(id);
    toast(`Mission #${id} cancelled.`, "ok");
    closeModal();
    await renderCurrent();
  } catch (error) {
    toast(error instanceof ApiError ? error.message : "Cancellation failed.", "bad");
  }
}

function startRefresh() {
  if (state.refreshTimer) clearInterval(state.refreshTimer);
  state.refreshTimer = setInterval(async () => {
    if (document.hidden) return;
    state.refreshTicks += 1;
    if (state.refreshTicks % 15 === 0) {
      try {
        const session = await api.session();
        if (!session.authenticated) {
          showLogin("Session expired. Unlock again.");
          return;
        }
      } catch {
        setConnection("bad", "Offline");
        return;
      }
    }
    if (document.activeElement && document.activeElement.closest("form")) return;
    await renderCurrent();
  }, 20_000);
}

function closeStream() {
  if (state.stream) {
    state.stream.close();
    state.stream = null;
  }
}

function connectStream() {
  closeStream();
  if (!("EventSource" in window)) {
    state.streamStatus = "polling";
    setConnection("warn", "Polling");
    return;
  }
  state.streamStatus = "connecting";
  setConnection("warn", "Connecting");
  const stream = new EventSource("/api/events/stream");
  state.stream = stream;
  stream.addEventListener("open", () => {
    state.streamStatus = "live";
    setConnection("ok", "Live");
  });
  stream.addEventListener("snapshot", (event) => {
    try {
      const snapshot = JSON.parse(event.data);
      updateCommandSnapshot(snapshot);
      maybeNotify(snapshot.alerts || []);
    } catch {
      // Ignore malformed stream frames; polling remains available.
    }
  });
  stream.addEventListener("error", () => {
    state.streamStatus = "reconnecting";
    setConnection("warn", "Reconnecting");
  });
}

function updateCommandSnapshot(snapshot) {
  if (state.route.view !== "command") return;
  const counts = snapshot.counts || {};
  const byState = counts.by_state || {};
  const active = (byState.running || 0) + (byState.pending || 0);
  const values = {
    "stat-verified": counts.verified_distinct,
    "stat-active": active,
    "stat-alerts": (snapshot.alerts || []).length,
    "stat-evidence": counts.evidence_entries,
  };
  for (const [id, value] of Object.entries(values)) {
    const node = document.getElementById(id);
    if (node) node.textContent = formatNumber(value);
  }
}

function maybeNotify(alerts) {
  if (!alerts.length) return;
  if ((localStorage.getItem("sauron.notifications") || "off") !== "on") return;
  if (!("Notification" in window) || Notification.permission !== "granted") return;
  const first = alerts[0];
  const key = `${first.mission_id}:${first.level}:${first.title}`;
  if (key === state.lastAlertKey) return;
  const hadPrevious = Boolean(state.lastAlertKey);
  state.lastAlertKey = key;
  try {
    localStorage.setItem("sauron.lastAlert", key);
  } catch {
    // ignore storage failure
  }
  if (!hadPrevious) return;
  new Notification(`SAURON: ${first.title}`, {
    body: first.detail,
    icon: "/icons/icon-192.png",
    tag: "sauron-alert",
  });
}

async function toggleNotifications() {
  if (!("Notification" in window)) {
    toast("Notifications are not supported in this browser.", "bad");
    return;
  }
  const permission = await Notification.requestPermission();
  if (permission === "granted") {
    localStorage.setItem("sauron.notifications", "on");
    toast("Local alerts enabled.", "ok");
    await renderSettings();
  } else {
    localStorage.setItem("sauron.notifications", "off");
    toast("Notification permission was not granted.", "bad");
  }
}

async function installApp() {
  if (!state.installPrompt) {
    toast("Use Chrome’s menu → Add to Home screen.", "bad");
    return;
  }
  state.installPrompt.prompt();
  const choice = await state.installPrompt.userChoice;
  if (choice.outcome === "accepted") {
    toast("SAURON installed.", "ok");
  }
  state.installPrompt = null;
}

async function saveRuntimeSettings(event) {
  if (event) event.preventDefault();
  const form = $("#settings-form");
  if (!form) return;
  const values = {};
  for (const input of form.querySelectorAll("input[name]")) {
    const value = Number(input.value);
    if (!Number.isFinite(value)) {
      toast(`Invalid value for ${input.name}.`, "bad");
      return;
    }
    values[input.name] = value;
  }
  try {
    await api.saveSettings(values);
    toast("Runtime settings saved. Restart the server to apply.", "ok");
    await renderSettings();
  } catch (error) {
    toast(error instanceof ApiError ? error.message : "Could not save settings.", "bad");
  }
}

function handleAction(event) {
  const actionEl = event.target.closest("[data-action]");
  if (!actionEl) return;
  const action = actionEl.dataset.action;
  const id = Number(actionEl.dataset.id || 0);
  if (action === "open-mission") openMission(id);
  else if (action === "run-queue") runQueue();
  else if (action === "approve-mission") approveMission(id);
  else if (action === "cancel-mission") cancelMission(id);
  else if (action === "retry") renderCurrent();
  else if (action === "go-missions") navigate("missions");
  else if (action === "logout") logout();
  else if (action === "save-chat") saveChatAsMission();
  else if (action === "clear-chat") {
    state.chat = [];
    saveJson("sauron.chat", state.chat);
    renderIntel();
  } else if (action === "toggle-notifications") toggleNotifications();
  else if (action === "install-app") installApp();
  else if (action === "filter-missions") {
    const status = actionEl.dataset.status === "all" ? "" : actionEl.dataset.status;
    const kind = actionEl.dataset.kind === "all" ? "" : actionEl.dataset.kind;
    navigate("missions", { status, kind });
  }
}

function handleSubmit(event) {
  const form = event.target;
  if (form.id === "settings-form") saveRuntimeSettings(event);
  else if (form.id === "mission-form") submitMission(event);
  else if (form.id === "plan-form") submitPlan(event);
  else if (form.id === "probe-form") submitProbe(event);
  else if (form.id === "council-form") submitCouncil(event);
  else if (form.id === "chat-form") sendChat(event);
  else if (form.id === "knowledge-form") {
    event.preventDefault();
    navigate("knowledge", { q: $("#knowledge-query", form).value.trim() });
  }
}

function handleViewClick(event) {
  const viewButton = event.target.closest("[data-view]");
  if (!viewButton) return;
  if (event.target.closest("[data-action]")) return;
  event.preventDefault();
  navigate(viewButton.dataset.view);
}

function handleKeydown(event) {
  if (event.key !== "Escape") return;
  if (!$("#modal").hidden) closeModal();
  else if (!$("#more-sheet").hidden) closeSheet();
}

function registerServiceWorker() {
  if (!("serviceWorker" in navigator)) return;
  navigator.serviceWorker.register("/sw.js").catch(() => {
    // Offline shell is a progressive enhancement; the app still works online.
  });
}

function init() {
  $$("[data-icon]").forEach((node) => {
    node.innerHTML = icon(node.dataset.icon);
  });
  $("#login-form").addEventListener("submit", login);
  $("#refresh-btn").addEventListener("click", renderCurrent);
  $("#logout-btn").addEventListener("click", logout);
  $("#login-screen").hidden = false;
  document.addEventListener("click", handleViewClick);
  document.addEventListener("click", handleAction);
  document.addEventListener("click", (event) => {
    if (event.target.closest("[data-close-sheet]")) closeSheet();
    if (event.target.closest("[data-close-modal]")) closeModal();
  });
  document.addEventListener("submit", handleSubmit);
  document.addEventListener("keydown", handleKeydown);
  window.addEventListener("hashchange", onRouteChange);
  window.addEventListener("online", () => {
    $("#offline-banner").hidden = true;
    setConnection("warn", "Reconnecting");
    renderCurrent();
  });
  window.addEventListener("offline", () => {
    $("#offline-banner").hidden = false;
    setConnection("bad", "Offline");
  });
  window.addEventListener("beforeinstallprompt", (event) => {
    event.preventDefault();
    state.installPrompt = event;
  });
  registerServiceWorker();
  checkSession();
}

init();
