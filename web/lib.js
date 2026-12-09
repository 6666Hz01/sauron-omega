// Pure helpers shared by the PWA and its Node tests. No DOM access here.

export const VIEW_META = {
  command: {
    title: "Command Center",
    subtitle: "Live system health, mission flow and alerts",
    icon: "command",
    group: "primary",
  },
  agents: {
    title: "Agent Network",
    subtitle: "Built-in workers, governance roles and workload",
    icon: "agents",
    group: "primary",
  },
  missions: {
    title: "Mission Control",
    subtitle: "Submit, prioritize, approve and inspect missions",
    icon: "missions",
    group: "primary",
  },
  intel: {
    title: "Central Intelligence",
    subtitle: "Strategy conversation with the configured model",
    icon: "intel",
    group: "primary",
  },
  councils: {
    title: "Councils",
    subtitle: "Analyst, critic and synthesizer passes",
    icon: "council",
    group: "more",
  },
  research: {
    title: "Research Laboratory",
    subtitle: "Real external probes, sources and evidence",
    icon: "research",
    group: "more",
  },
  development: {
    title: "Development Laboratory",
    subtitle: "Code tasks and test results",
    icon: "development",
    group: "more",
  },
  knowledge: {
    title: "Knowledge & Memory",
    subtitle: "Verified evidence, decisions and lessons",
    icon: "knowledge",
    group: "more",
  },
  evolution: {
    title: "System Evolution",
    subtitle: "Proposed changes, approvals and rollback history",
    icon: "evolution",
    group: "more",
  },
  governance: {
    title: "Governance & Security",
    subtitle: "Policies, approvals, audit trail and boundaries",
    icon: "governance",
    group: "more",
  },
  settings: {
    title: "Settings",
    subtitle: "Providers, session, notifications and installation",
    icon: "settings",
    group: "more",
  },
};

export const PRIMARY_VIEWS = ["command", "agents", "missions", "intel"];
export const MORE_VIEWS = [
  "councils",
  "research",
  "development",
  "knowledge",
  "evolution",
  "governance",
  "settings",
];
export const ALL_VIEWS = [...PRIMARY_VIEWS, "more", ...MORE_VIEWS];

const STATUS_LABELS = {
  pending: "Pending",
  running: "Running",
  executed: "Executed",
  verified: "Verified",
  no_change: "No change",
  rejected: "Rejected",
  failed: "Failed",
  blocked: "Blocked",
  cancelled: "Cancelled",
};

const STATUS_TONES = {
  pending: "neutral",
  running: "info",
  executed: "info",
  verified: "ok",
  no_change: "ok",
  rejected: "warn",
  failed: "bad",
  blocked: "warn",
  cancelled: "neutral",
};

const KIND_LABELS = {
  echo: "Echo self-test",
  http_probe: "External probe",
  ai_answer: "Model answer",
  council: "Council session",
  deploy: "Deployment",
  release: "Release",
  external_account_change: "External account change",
  credential_rotation: "Credential rotation",
  production_migration: "Production migration",
};

export function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (character) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  }[character]));
}

export function safeUrl(value) {
  try {
    const url = new URL(String(value));
    return url.protocol === "http:" || url.protocol === "https:" ? url.href : "";
  } catch {
    return "";
  }
}

export function parseRoute(hash = "") {
  const raw = String(hash || "").replace(/^#\/?/, "");
  const [path, query = ""] = raw.split("?");
  const requested = path || "command";
  const view = Object.prototype.hasOwnProperty.call(VIEW_META, requested)
    ? requested
    : "command";
  const params = {};
  for (const [key, value] of new URLSearchParams(query)) {
    params[key] = value;
  }
  return { view, params };
}

export function routeHash(view, params = {}) {
  const safeView = Object.prototype.hasOwnProperty.call(VIEW_META, view)
    ? view
    : "command";
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== "") {
      search.set(key, String(value));
    }
  }
  const suffix = search.toString();
  return `#/${safeView}${suffix ? `?${suffix}` : ""}`;
}

export function statusLabel(status) {
  return STATUS_LABELS[String(status)] || String(status || "unknown");
}

export function statusTone(status) {
  return STATUS_TONES[String(status)] || "neutral";
}

export function kindLabel(kind) {
  return KIND_LABELS[String(kind)] || String(kind || "unknown");
}

export function severityTone(level) {
  return level === "critical" ? "bad" : level === "warning" ? "warn" : "info";
}

export function formatNumber(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return "0";
  return new Intl.NumberFormat(undefined, { notation: "compact" }).format(number);
}

export function formatBytes(value) {
  const bytes = Number(value);
  if (!Number.isFinite(bytes) || bytes < 0) return "—";
  if (bytes < 1024) return `${bytes} B`;
  const units = ["KB", "MB", "GB"];
  let size = bytes / 1024;
  let index = 0;
  while (size >= 1024 && index < units.length - 1) {
    size /= 1024;
    index += 1;
  }
  return `${size.toFixed(size >= 10 ? 0 : 1)} ${units[index]}`;
}

export function formatTime(value) {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return date.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function formatRelative(value, now = Date.now()) {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  const seconds = Math.round((date.getTime() - now) / 1000);
  const absolute = Math.abs(seconds);
  const suffix = seconds >= 0 ? "from now" : "ago";
  if (absolute < 45) return seconds >= 0 ? "in a moment" : "just now";
  const units = [
    ["year", 31_536_000],
    ["month", 2_592_000],
    ["day", 86_400],
    ["hour", 3_600],
    ["minute", 60],
  ];
  for (const [unit, size] of units) {
    if (absolute >= size) {
      const count = Math.round(absolute / size);
      return `${count} ${unit}${count === 1 ? "" : "s"} ${suffix}`;
    }
  }
  return `${absolute} seconds ${suffix}`;
}

export function truncate(value, max = 180) {
  const text = String(value ?? "").replace(/\s+/g, " ").trim();
  return text.length > max ? `${text.slice(0, Math.max(0, max - 1)).trimEnd()}…` : text;
}

export function initials(value) {
  return String(value || "?")
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((part) => part[0].toUpperCase())
    .join("");
}

export function parseCouncil(content) {
  try {
    const parsed = typeof content === "string" ? JSON.parse(content) : content;
    if (
      parsed &&
      typeof parsed === "object" &&
      Array.isArray(parsed.opinions) &&
      typeof parsed.synthesis === "string"
    ) {
      return parsed;
    }
  } catch {
    return null;
  }
  return null;
}

export function isTerminal(status) {
  return ["verified", "no_change", "rejected", "failed", "cancelled"].includes(
    String(status),
  );
}
