#!/usr/bin/env node
// Unit tests for the pure helpers in Model.js. Run with: node tests/test_model.js

const assert = require("node:assert");
const Model = require("../Model.js");

const tr = (key, english) => english;
const fmt = (value) => String(value);

let passed = 0;
function test(name, fn) {
  fn();
  passed += 1;
  console.log("ok - " + name);
}

test("parseStatus fills defaults for empty input", () => {
  const status = Model.parseStatus("");
  assert.equal(status.configured, false);
  assert.equal(status.running, false);
  assert.equal(status.state.phase, "idle");
  assert.deepEqual(status.logTail, []);
});

test("parseStatus tolerates malformed JSON", () => {
  const status = Model.parseStatus("{nope");
  assert.equal(status.configured, false);
  assert.equal(status.ok, false);
});

test("parseStatus merges known and unknown fields", () => {
  const status = Model.parseStatus(JSON.stringify({
    ok: true,
    configured: true,
    initialized: true,
    running: true,
    extra: 7,
    config: { enabled: true, intervalSec: 300 },
    state: { phase: "syncing", progress: 0.42, custom: "kept" },
    logTail: ["line"]
  }));
  assert.equal(status.ok, true);
  assert.equal(status.extra, 7);
  assert.equal(status.state.custom, "kept");
  assert.deepEqual(status.logTail, ["line"]);
});

test("parseStatus keeps the account email on entries", () => {
  const status = Model.parseStatus(JSON.stringify({
    ok: true,
    configured: true,
    entries: [{
      id: "entry-0",
      local: "/tmp/test",
      remote: "gdrive:test",
      email: "cuenta@gmail.com",
      state: { phase: "idle" }
    }]
  }));
  assert.equal(status.entries[0].email, "cuenta@gmail.com");
  assert.equal(Model.entryOf(status, "entry-0").email, "cuenta@gmail.com");

  const flat = Model.parseStatus(JSON.stringify({
    configured: true,
    local: "/tmp/test",
    remote: "gdrive:test",
    email: "plana@gmail.com"
  }));
  assert.equal(Model.entryOf(flat, "entry-0").email, "plana@gmail.com");
});

test("parseStatus and entriesOf keep a genuinely empty folder list", () => {
  const status = Model.parseStatus(JSON.stringify({ ok: true, configured: false, entries: [] }));
  assert.deepEqual(status.entries, []);
  assert.deepEqual(Model.entriesOf(status), []);
  assert.equal(Model.entryOf(status, "entry-0"), null);
  assert.equal(Model.phaseKey(status), "notConfigured");
  assert.equal(Model.isBusy(status), false);
});

test("parseStatus keeps the Google account connection flag", () => {
  const status = Model.parseStatus(JSON.stringify({
    accountConnected: true,
    accountRemotes: ["gdrive"],
    configured: false,
    entries: []
  }));
  assert.equal(status.accountConnected, true);
  assert.deepEqual(status.accountRemotes, ["gdrive"]);
  assert.equal(Model.defaultStatus().accountConnected, false);
});

test("parseStatus keeps the browser login link", () => {
  const link = "http://127.0.0.1:53682/auth?state=1";
  const status = Model.parseStatus(JSON.stringify({ loginUrl: link }));
  assert.equal(status.loginUrl, link);
  assert.equal(Model.defaultStatus().loginUrl, "");
});

test("phaseKey covers every panel state", () => {
  const base = { configured: true, initialized: true, running: false, config: { enabled: true }, state: { phase: "idle" } };
  assert.equal(Model.phaseKey({ configured: false, state: {} }), "notConfigured");
  assert.equal(Model.phaseKey({ ...base, running: true, state: { phase: "syncing" } }), "syncing");
  assert.equal(Model.phaseKey({ ...base, running: true, state: { phase: "resync" } }), "resync");
  assert.equal(Model.phaseKey({ ...base, running: true, state: { phase: "checking" } }), "checking");
  assert.equal(Model.phaseKey({ ...base, initialized: false, state: { phase: "resync-needed" } }), "resyncNeeded");
  assert.equal(Model.phaseKey({ ...base, state: { phase: "error" } }), "error");
  assert.equal(Model.phaseKey({ ...base, config: { enabled: false } }), "disabled");
  assert.equal(Model.phaseKey(base), "idle");
});

test("hasError only marks real errors", () => {
  assert.equal(Model.hasError({ configured: true, initialized: false, state: { phase: "resync-needed" } }), false);
  assert.equal(Model.hasError({ configured: true, initialized: true, state: { phase: "error" } }), true);
  assert.equal(Model.hasError({ configured: false, state: {} }), false);
});

test("isForceable spots the delete guard message", () => {
  assert.equal(Model.isForceable({ state: { lastError: "too many deletes (>10%, 2 of 5)" } }), true);
  assert.equal(Model.isForceable({ state: { lastError: "max-delete threshold exceeded" } }), true);
  assert.equal(Model.isForceable({ state: { lastError: "network unreachable" } }), false);
});

test("progress prefers bytes then transfers", () => {
  assert.equal(Model.progressText({ state: { totalBytes: 1000, bytes: 500 } }, fmt), "500 B / 1 KB");
  assert.equal(Model.progressText({ state: { totalTransfers: 4, transfers: 1 } }, fmt), "1 / 4");
  assert.equal(Model.progressText({ state: {} }, fmt), "");
});

test("speed and eta format human values", () => {
  assert.equal(Model.speedText({ state: { speed: 2048 } }, fmt), "2.05 KB/s");
  assert.equal(Model.etaText({ state: { eta: 5 } }, tr, fmt), "5 s");
  assert.equal(Model.etaText({ state: { eta: 125 } }, tr, fmt), "2 min");
  assert.equal(Model.etaText({ state: { eta: 3700 } }, tr, fmt), "1 h");
  assert.equal(Model.etaText({ state: { eta: 0 } }, tr, fmt), "");
});

test("summary lists only non-zero counters", () => {
  assert.equal(Model.summaryText({ state: { transfers: 2, deletes: 1, errors: 0 } }, tr, fmt), "2 transferred · 1 deleted");
  assert.equal(Model.summaryText({ state: {} }, tr, fmt), "");
});

test("relativeTime and untilTime speak in minutes and hours", () => {
  const now = 1_700_000_000_000;
  assert.equal(Model.relativeTime(0, now, tr, fmt), "Never");
  assert.equal(Model.relativeTime(now / 1000 - 20, now, tr, fmt), "Just now");
  assert.equal(Model.relativeTime(now / 1000 - 180, now, tr, fmt), "3m ago");
  assert.equal(Model.relativeTime(now / 1000 - 7200, now, tr, fmt), "2h ago");
  assert.equal(Model.relativeTime(now / 1000 - 86400 * 3, now, tr, fmt), "3d ago");
  assert.equal(Model.untilTime(now / 1000 + 125, now, tr, fmt), "in 2m");
  assert.equal(Model.untilTime(now / 1000 + 7200, now, tr, fmt), "in 2h");
});

test("formatBytes scales to decimal units", () => {
  assert.equal(Model.formatBytes(0, fmt), "0 B");
  assert.equal(Model.formatBytes(999, fmt), "999 B");
  assert.equal(Model.formatBytes(1500, fmt), "1.5 KB");
  assert.equal(Model.formatBytes(10_000_000, fmt), "10 MB");
});

test("parseAction reads the last JSON line", () => {
  assert.deepEqual(Model.parseAction('noise\n{"ok":true,"summary":"2 transferred"}'), {
    ok: true, error: "", needsResync: false, busy: false, skipped: false, summary: "2 transferred"
  });
  assert.equal(Model.parseAction('{"ok":false,"needsResync":true,"error":"resync"}').needsResync, true);
  assert.equal(Model.parseAction("").ok, false);
  assert.equal(Model.parseAction("not json").ok, false);
});

test("mode and interval helpers round-trip", () => {
  assert.equal(Model.modeKey("path1"), "local");
  assert.equal(Model.modeKey("path2"), "remote");
  assert.equal(Model.modeKey("newer"), "newer");
  assert.equal(Model.modeValue("local"), "path1");
  assert.equal(Model.modeValue("remote"), "path2");
  assert.equal(Model.intervalMinutes({ intervalSec: 600 }), 10);
  assert.equal(Model.intervalMinutes({}), 5);
  assert.equal(Model.intervalMinutes({ intervalSec: 30 }), 1);
});

test("isBusy follows the engine running flag", () => {
  assert.equal(Model.isBusy({ running: true }), true);
  assert.equal(Model.isBusy({ running: false }), false);
  assert.equal(Model.isBusy(null), false);
});

console.log("\n" + passed + " tests passed");
