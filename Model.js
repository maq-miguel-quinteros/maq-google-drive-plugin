// Pure helpers for the Google Drive sync panel. Kept free of QML so the
// parsing and formatting can be exercised with node.
//
// The engine reports one entry per local -> Drive folder pair. The status
// shape can also be the flat single-entry shape (older engine versions), which
// is normalized into an entries list.

function defaultState() {
  return {
    running: false,
    phase: "idle",
    pid: 0,
    startedAt: 0,
    finishedAt: 0,
    lastRunAt: 0,
    lastSuccessAt: 0,
    lastExitCode: null,
    lastError: "",
    summary: "",
    initialized: false,
    initializedAt: 0,
    local: "",
    remote: "",
    bytes: 0,
    totalBytes: 0,
    transfers: 0,
    totalTransfers: 0,
    deletes: 0,
    errors: 0,
    speed: 0,
    eta: 0,
    elapsed: 0,
    progress: 0
  }
}

function defaultStatus() {
  return {
    ok: false,
    app: "maq-gdrive-sync",
    rcloneInstalled: false,
    rcloneVersion: "",
    accountConnected: false,
    accountRemotes: [],
    loginUrl: "",
    configured: false,
    configError: "",
    entries: [],
    state: defaultState(),
    running: false,
    nextRunAt: 0,
    logTail: []
  }
}

function parseStatus(raw) {
  var text = String(raw || "").trim()
  if (text === "") return defaultStatus()
  try {
    var parsed = JSON.parse(text)
    if (!parsed || typeof parsed !== "object") return defaultStatus()
    var status = defaultStatus()
    for (var key in parsed) status[key] = parsed[key]
    // An explicit empty list means the person removed every folder. Only the
    // old flat status shape (no entries field) needs a synthesized entry.
    if (!Array.isArray(parsed.entries)) {
      status.entries = [{
        id: "entry-0",
        local: parsed.local || "",
        remote: parsed.remote || "",
        remoteId: String(parsed.remoteId || (parsed.config && parsed.config.remoteId) || ""),
        intervalSec: parsed.intervalSec || 300,
        enabled: parsed.enabled === true,
        resyncMode: parsed.resyncMode || "newer",
        maxDeletePercent: parsed.maxDeletePercent == null ? 50 : parsed.maxDeletePercent,
        excludes: parsed.excludes || [],
        email: String(parsed.email || (parsed.config && parsed.config.email) || ""),
        initialized: parsed.initialized === true,
        running: parsed.running === true,
        nextRunAt: parsed.nextRunAt || 0,
        error: parsed.error || "",
        state: parsed.state || defaultState()
      }]
    }
    var entries = []
    for (var i = 0; i < status.entries.length; i++) {
      var entry = status.entries[i]
      if (!entry || typeof entry !== "object") continue
      var state = {}
      for (var stateField in entry) state[stateField] = entry[stateField]
      entries.push({
        id: String(entry.id || "entry-" + i),
        local: String(entry.local || ""),
        remote: String(entry.remote || ""),
        remoteId: String(entry.remoteId || ""),
        intervalSec: Number(entry.intervalSec || 300),
        enabled: entry.enabled === true,
        resyncMode: String(entry.resyncMode || "newer"),
        maxDeletePercent: Number(entry.maxDeletePercent == null ? 50 : entry.maxDeletePercent),
        excludes: Array.isArray(entry.excludes) ? entry.excludes : [],
        email: String(entry.email || ""),
        driveRoot: entry.driveRoot === true,
        initialized: entry.initialized === true,
        running: entry.running === true,
        nextRunAt: Number(entry.nextRunAt || 0),
        error: String(entry.error || ""),
        state: state
      })
    }
    status.entries = entries
    if (!status.state || typeof status.state !== "object") status.state = defaultState()
    var state = {}
    for (var stateField2 in status.state) state[stateField2] = status.state[stateField2]
    status.state = state
    if (!status.config || typeof status.config !== "object") status.config = {}
    if (!Array.isArray(status.logTail)) status.logTail = []
    return status
  } catch (e) {
    return defaultStatus()
  }
}

function parseAction(raw) {
  var text = String(raw || "").trim()
  if (text === "") return { ok: false, error: "" }
  try {
    var parsed = JSON.parse(text.split("\n").pop())
    if (!parsed || typeof parsed !== "object") return { ok: false, error: "" }
    return {
      ok: parsed.ok === true,
      error: String(parsed.error || ""),
      needsResync: parsed.needsResync === true,
      busy: parsed.busy === true,
      skipped: parsed.skipped === true,
      summary: String(parsed.summary || "")
    }
  } catch (e) {
    return { ok: false, error: "" }
  }
}

function entriesOf(status) {
  var list = status ? status.entries : null
  if (Array.isArray(list)) return list
  var first = status || {}
  var flatState = first.state || defaultState()
  var flatConfig = first.config || {}
  return [{
    id: "entry-0",
    local: String(first.local || flatConfig.local || ""),
    remote: String(first.remote || flatConfig.remote || ""),
    remoteId: String(first.remoteId || flatConfig.remoteId || ""),
    intervalSec: Number(first.intervalSec || flatConfig.intervalSec || 300),
    enabled: first.enabled === true || flatConfig.enabled === true,
    resyncMode: String(first.resyncMode || flatConfig.resyncMode || "newer"),
    maxDeletePercent: first.maxDeletePercent == null ? (flatConfig.maxDeletePercent == null ? 50 : flatConfig.maxDeletePercent) : first.maxDeletePercent,
    excludes: Array.isArray(first.excludes) ? first.excludes : (Array.isArray(flatConfig.excludes) ? flatConfig.excludes : []),
    email: String(first.email || flatConfig.email || ""),
    initialized: first.initialized === true,
    running: first.running === true,
    nextRunAt: Number(first.nextRunAt || 0),
    error: String(first.error || ""),
    state: flatState
  }]
}

function entryOf(status, id) {
  var list = entriesOf(status)
  var fallbackId = (status && status.activeEntryId) || (status && status.entryId) || "entry-0"
  for (var i = 0; i < list.length; i++) {
    if (list[i].id === id) return list[i]
    if (id === fallbackId) return list[i]
  }
  return list.length > 0 ? list[0] : null
}

function translator(tr) {
  return typeof tr === "function" ? tr : function(key, english) { return english }
}

function formatter(fmt) {
  return typeof fmt === "function" ? fmt : function(value) { return String(value) }
}

function phaseKey(status) {
  var entry = entryOf(status, status && status.activeEntryId)
  var state = entry && entry.state ? entry.state : {}
  var configured = false
  if (status) {
    if (status.configured === true) configured = true
    else if (Array.isArray(status.entries) && status.entries.length > 0) configured = true
    else if (status.initialized === true) configured = true
  }
  if (!configured) return "notConfigured"
  if (entry && entry.running === true) {
    if (state.phase === "resync") return "resync"
    if (state.phase === "checking") return "checking"
    return "syncing"
  }
  if (state.phase === "resync-needed") return "resyncNeeded"
  if (state.phase === "error") return "error"
  if (!(entry && entry.initialized === true)) return "resyncNeeded"
  if (!(entry && entry.enabled === true)) return "disabled"
  return "idle"
}

function isBusy(status) {
  if (!status) return false
  if (status.running === true) return true
  if (status.entry && status.entry.running === true) return true
  if (Array.isArray(status.entries)) {
    var entry = entryOf(status, status.activeEntryId)
    if (entry && entry.running === true) return true
  }
  return false
}

function hasError(status) {
  return phaseKey(status) === "error"
}

function isForceable(status) {
  if (!status) return false
  var state = status.state
  if (!state && status.entry && status.entry.state) state = status.entry.state
  if (!state && Array.isArray(status.entries)) {
    var entry = entryOf(status, status.activeEntryId)
    if (entry) state = entry.state
  }
  var text = String((state && state.lastError) || "")
  return /too many deletes|max-delete|maximum delete/i.test(text)
}

function progressText(status, fmt) {
  var state = status && status.state ? status.state : {}
  var f = formatter(fmt)
  if (Number(state.totalBytes || 0) > 0) {
    return formatBytes(state.bytes, fmt) + " / " + formatBytes(state.totalBytes, fmt)
  }
  if (Number(state.totalTransfers || 0) > 0) {
    return f(state.transfers || 0) + " / " + f(state.totalTransfers || 0)
  }
  return ""
}

function speedText(status, fmt) {
  var state = status && status.state ? status.state : {}
  var speed = Number(state.speed || 0)
  return speed > 0 ? formatBytes(speed, fmt) + "/s" : ""
}

function etaText(status, tr, fmt) {
  var state = status && status.state ? status.state : {}
  var eta = Number(state.eta || 0)
  if (!isFinite(eta) || eta <= 0) return ""
  var t = translator(tr)
  if (eta < 60) return t("eta.seconds", "%1 s").replace("%1", fmt(Math.max(1, Math.round(eta))))
  if (eta < 3600) return t("eta.minutes", "%1 min").replace("%1", fmt(Math.max(1, Math.round(eta / 60))))
  return t("eta.hours", "%1 h").replace("%1", fmt(Math.max(1, Math.round(eta / 3600))))
}

function summaryText(status, tr, fmt) {
  var state = status && status.state ? status.state : {}
  var t = translator(tr)
  var f = formatter(fmt)
  var parts = []
  if (Number(state.transfers || 0) > 0) parts.push(t("transferred", "%1 transferred").replace("%1", f(state.transfers)))
  if (Number(state.deletes || 0) > 0) parts.push(t("deleted", "%1 deleted").replace("%1", f(state.deletes)))
  if (Number(state.errors || 0) > 0) parts.push(t("errors", "%1 errors").replace("%1", f(state.errors)))
  return parts.join(" · ")
}

function relativeTime(timestampSec, nowMs, tr, fmt) {
  var t = translator(tr)
  var f = formatter(fmt)
  var ts = Number(timestampSec || 0)
  if (!isFinite(ts) || ts <= 0) return t("never", "Never")
  var now = nowMs === undefined || nowMs === null ? Date.now() : Number(nowMs)
  var diff = Math.max(0, Math.floor((now - ts * 1000) / 1000))
  if (diff < 60) return t("justNow", "Just now")
  var minutes = Math.floor(diff / 60)
  if (minutes < 60) return t("minutesAgo", "%1m ago").replace("%1", f(minutes))
  var hours = Math.floor(minutes / 60)
  if (hours < 24) return t("hoursAgo", "%1h ago").replace("%1", f(hours))
  var days = Math.floor(hours / 24)
  if (days < 30) return t("daysAgo", "%1d ago").replace("%1", f(days))
  if (days < 365) return t("monthsAgo", "%1mo ago").replace("%1", f(Math.min(11, Math.floor(days / 30))))
  return t("yearsAgo", "%1y ago").replace("%1", f(Math.floor(days / 365)))
}

function untilTime(timestampSec, nowMs, tr, fmt) {
  var t = translator(tr)
  var f = formatter(fmt)
  var ts = Number(timestampSec || 0)
  if (!isFinite(ts) || ts <= 0) return t("never", "Never")
  var now = nowMs === undefined || nowMs === null ? Date.now() : Number(nowMs)
  var diff = Math.max(0, Math.ceil((ts * 1000 - now) / 1000))
  if (diff < 60) return t("inSeconds", "in %1s").replace("%1", f(Math.max(1, diff)))
  if (diff < 3600) return t("inMinutes", "in %1m").replace("%1", f(Math.max(1, Math.round(diff / 60))))
  return t("inHours", "in %1h").replace("%1", f(Math.max(1, Math.round(diff / 3600))))
}

function formatBytes(bytes, fmt) {
  var f = formatter(fmt)
  var value = Number(bytes || 0)
  if (!isFinite(value) || value <= 0) return f(0) + " B"
  var units = ["B", "KB", "MB", "GB", "TB"]
  var index = 0
  while (value >= 1000 && index < units.length - 1) {
    value = value / 1000
    index++
  }
  var decimals = value >= 100 || index === 0 ? 0 : (value >= 10 ? 1 : 2)
  return f(Number(value.toFixed(decimals))) + " " + units[index]
}

function folderFromRemote(remote) {
  var value = String((remote === undefined || remote === null) ? "" : remote)
  var idx = value.indexOf(":")
  var folder = idx >= 0 ? value.substring(idx + 1) : value
  return folder === "" ? "/" : folder
}

function driveRemoteFromFolder(folder) {
  var value = String((folder === undefined || folder === null) ? "" : folder).trim()
  if (value === "" || value === "/") return "gdrive:"
  if (value.indexOf(":") >= 0) return value
  return "gdrive:" + value
}

function modeKey(mode) {
  if (mode === "path1") return "local"
  if (mode === "path2") return "remote"
  return "newer"
}

function modeValue(key) {
  if (key === "local") return "path1"
  if (key === "remote") return "path2"
  return "newer"
}

function intervalMinutes(config) {
  var seconds = Number(config && config.intervalSec ? config.intervalSec : 300)
  return Math.max(1, Math.round(seconds / 60))
}

if (typeof module !== "undefined") {
  module.exports = {
    defaultState: defaultState,
    defaultStatus: defaultStatus,
    parseStatus: parseStatus,
    parseAction: parseAction,
    entriesOf: entriesOf,
    entryOf: entryOf,
    phaseKey: phaseKey,
    isBusy: isBusy,
    hasError: hasError,
    isForceable: isForceable,
    progressText: progressText,
    speedText: speedText,
    etaText: etaText,
    summaryText: summaryText,
    relativeTime: relativeTime,
    untilTime: untilTime,
    formatBytes: formatBytes,
    modeKey: modeKey,
    modeValue: modeValue,
    intervalMinutes: intervalMinutes,
    folderFromRemote: folderFromRemote,
    driveRemoteFromFolder: driveRemoteFromFolder
  }
}
