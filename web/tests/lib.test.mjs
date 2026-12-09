import test from "node:test";
import assert from "node:assert/strict";

import {
  escapeHtml,
  formatBytes,
  formatRelative,
  initials,
  isTerminal,
  kindLabel,
  parseCouncil,
  parseRoute,
  routeHash,
  safeUrl,
  statusLabel,
  statusTone,
  truncate,
} from "../lib.js";

test("parseRoute defaults to command and ignores unknown views", () => {
  assert.deepEqual(parseRoute(""), { view: "command", params: {} });
  assert.deepEqual(parseRoute("#/nope"), { view: "command", params: {} });
  assert.deepEqual(parseRoute("#/missions?status=failed"), {
    view: "missions",
    params: { status: "failed" },
  });
});

test("routeHash round-trips view and params", () => {
  assert.equal(routeHash("missions", { status: "failed", kind: "http_probe" }),
    "#/missions?status=failed&kind=http_probe");
  assert.equal(routeHash("unknown"), "#/command");
});

test("escapeHtml neutralizes markup and quotes", () => {
  assert.equal(escapeHtml('<img src=x onerror="alert(1)">'),
    "&lt;img src=x onerror=&quot;alert(1)&quot;&gt;");
  assert.equal(escapeHtml("a & b"), "a &amp; b");
});

test("safeUrl only accepts http and https", () => {
  assert.equal(safeUrl("https://example.com/a?b=1"), "https://example.com/a?b=1");
  assert.equal(safeUrl("javascript:alert(1)"), "");
  assert.equal(safeUrl("data:text/html,hi"), "");
  assert.equal(safeUrl("not a url"), "");
});

test("status helpers map known and unknown states", () => {
  assert.equal(statusLabel("verified"), "Verified");
  assert.equal(statusTone("failed"), "bad");
  assert.equal(statusTone("mystery"), "neutral");
  assert.equal(kindLabel("http_probe"), "External probe");
  assert.equal(isTerminal("verified"), true);
  assert.equal(isTerminal("running"), false);
});

test("parseCouncil rejects non-council payloads", () => {
  assert.equal(parseCouncil("plain text"), null);
  assert.equal(parseCouncil('{"opinions":[],"synthesis":"ok"}').synthesis, "ok");
  assert.equal(parseCouncil('{"opinions":"nope"}'), null);
});

test("formatting helpers are defensive", () => {
  assert.equal(formatBytes(1024), "1.0 KB");
  assert.equal(formatBytes(-1), "—");
  assert.equal(initials("Independent Evaluator"), "IE");
  assert.equal(truncate("abcdef", 5), "abcd…");
  assert.equal(formatRelative("not-a-date"), "—");
  assert.equal(formatRelative(new Date(Date.now() - 3_600_000).toISOString()).includes("hour"), true);
});
