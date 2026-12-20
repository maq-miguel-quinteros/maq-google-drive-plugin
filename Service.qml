import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import Quickshell
import Quickshell.Io
import qs.Commons
import "Model.js" as Model

// Owns every call into gdrive_sync.py. The panel only reads properties and
// calls the small action functions, so the rclone process and its state file
// stay in one place.
Item {
  id: root

  property var status: Model.defaultStatus()
  property string activeEntryId: "entry-0"
  property string lastAction: ""
  property string lastActionError: ""
  property bool actionRunning: false
  property bool quickRunning: false
  property bool panelOpen: false

  readonly property var entries: Model.entriesOf(status)
  readonly property var entry: Model.entryOf(status, root.activeEntryId)
  readonly property bool configured: status.configured === true
  readonly property bool accountConnected: status.accountConnected === true
  readonly property string loginUrl: String(status.loginUrl || "")
  readonly property bool initialized: root.entry ? root.entry.initialized === true : false
  readonly property bool enabled: root.entry ? root.entry.enabled === true : false
  readonly property bool running: root.entry ? root.entry.running === true : false
  readonly property bool hasError: Model.hasError(root.entry ? root.entry : status)
  readonly property bool canForce: Model.isForceable(root.entry ? root.entry : status)
  readonly property bool autoEnabled: {
    var list = Model.entriesOf(status)
    for (var i = 0; i < list.length; i++) {
      if (list[i].enabled === true && list[i].initialized === true) return true
    }
    return false
  }
  readonly property string phase: Model.phaseKey(status)
  readonly property string lastError: String((root.entry && root.entry.state) ? root.entry.state.lastError || "" : "")
  readonly property string rcloneVersion: String(status.rcloneVersion || "")
  readonly property bool rcloneInstalled: status.rcloneInstalled === true
  readonly property bool pickingFolder: folderPicker.running
  readonly property int intervalSec: Number((root.entry && root.entry.intervalSec) || (status.config ? status.config.intervalSec || 300 : 300))
  readonly property int autoIntervalSec: Math.max(60, Number(root.status.intervalSec || 300))
  readonly property int syncQueueCount: _syncQueue.length
  readonly property var queuedSyncIds: {
    var map = {}
    for (var i = 0; i < _syncQueue.length; i++) map[_syncQueue[i].id] = i + 1
    return map
  }

  signal actionFinished(string action, bool ok, string error)
  signal statusLoaded()
  signal folderPicked(string target, string path)
  signal queueItemDropped(string id)

  readonly property var config: {
    var entry = root.entry
    if (!entry) return ({})
    return {
      local: String(entry.local || ""),
      remote: String(entry.remote || ""),
      intervalSec: Number(entry.intervalSec || 300),
      enabled: entry.enabled === true,
      resyncMode: String(entry.resyncMode || "newer"),
      maxDeletePercent: Number(entry.maxDeletePercent == null ? 50 : entry.maxDeletePercent),
      excludes: Array.isArray(entry.excludes) ? entry.excludes : [],
      email: String(entry.email || (root.status.config && root.status.config.email) || "")
    }
  }

  readonly property string enginePath: {
    var url = Qt.resolvedUrl("gdrive_sync.py").toString()
    if (url.indexOf("file://") === 0) url = url.substring(7)
    return decodeURIComponent(url)
  }

  property string _statusOutput: ""
  property string _actionOutput: ""
  property string _actionName: ""
  property string _quickOutput: ""
  property string _quickName: ""
  property string _pendingEntryId: "entry-0"
  property string _quickPendingEntryId: "entry-0"
  property bool _refreshQueued: false
  property bool _autoStarted: false
  property var _syncQueue: []
  property string _activeSyncId: ""
  property bool _pendingEnableAllSync: false
  property string _removedEntryId: ""
  property string _disabledEntryId: ""
  property string _pendingEnableSyncId: ""
  property bool _loginRestarting: false
  property string _pickTarget: "drive"

  function refresh() {
    if (statusProcess.running) {
      _refreshQueued = true
      return
    }
    _refreshQueued = false
    _statusOutput = ""
    statusProcess.command = ["python3", enginePath, "status"]
    statusProcess.running = true
  }

  function saveConfig(local, remote, mode, entryId) {
    runAction("save", [
      "config", "set",
      "--entry", String(entryId || "entry-0"),
      "--local", String(local),
      "--remote", String(remote),
      "--mode", String(mode)
    ])
  }

  function addEntry(local, remote, mode, maxDeletePercent) {
    return runAction("add", [
      "entries", "add",
      "--local", String(local),
      "--remote", String(remote),
      "--mode", String(mode),
      "--max-delete", String(Math.max(0, Math.min(100, Number(maxDeletePercent === undefined ? 50 : maxDeletePercent))))
    ])
  }

  function removeEntry(entryId) {
    _removedEntryId = String(entryId)
    return runAction("remove", ["entries", "remove", "--id", String(entryId)])
  }

  function syncEntryNow(entryId, auto) {
    _enqueueSync(String(entryId), "sync", false, auto === true)
  }

  function setAllEnabled(value) {
    return runAction("enable-all", ["entries", "set-all", "--enabled", value ? "true" : "false"])
  }

  function setSettings(intervalMinutes, syncOnStart) {
    return runAction("settings", [
      "settings", "set",
      "--interval", String(Math.max(1, Math.round(Number(intervalMinutes) || 5))),
      "--sync-on-start", syncOnStart ? "true" : "false"
    ])
  }

  function enableAllAndSync() {
    _pendingEnableAllSync = true
    return setAllEnabled(true)
  }

  function enableAndSync(entryId) {
    _pendingEnableSyncId = String(entryId)
    return runAction("enable", ["config", "set", "--entry", String(entryId), "--enabled", "true"])
  }

  function syncAllEntries() {
    var list = Model.entriesOf(status)
    for (var i = 0; i < list.length; i++) {
      var item = list[i]
      if (item.initialized === true) _enqueueSync(String(item.id), "sync", false)
    }
  }

  function _entrySyncActive(id) {
    if (_activeSyncId !== "" && _activeSyncId === id) return true
    var item = root.entryFor(id)
    return item && String(item.id) === id ? item.running === true : false
  }

  function _entryFingerprintParts(entry) {
    if (!entry) return null
    var local = String(entry.local || "")
    var remote = String(entry.remote || "")
    var remoteId = String(entry.remoteId || "")
    var driveRoot = entry.driveRoot === true
    return {
      fp: [local, remote, remoteId, driveRoot].join("|"),
      local: local,
      remote: remote
    }
  }

  function _entryFingerprint(entry) {
    var parts = _entryFingerprintParts(entry)
    return parts ? parts.fp : ""
  }

  function _enqueueSync(id, action, enable, auto) {
    if (_entrySyncActive(id)) return
    var parts = _entryFingerprintParts(root.entryFor(id))
    var fp = parts ? parts.fp : ""
    var local = parts ? parts.local : ""
    var remote = parts ? parts.remote : ""
    var found = false
    var next = []
    for (var i = 0; i < _syncQueue.length; i++) {
      var item = _syncQueue[i]
      if (item.id === id) {
        next.push({ id: id, action: action, enable: enable === true, auto: auto === true, fp: fp, local: local, remote: remote })
        found = true
      } else {
        next.push(item)
      }
    }
    if (!found) next.push({ id: id, action: action, enable: enable === true, auto: auto === true, fp: fp, local: local, remote: remote })
    _syncQueue = next
    _runNextQueued()
  }

  function clearSyncQueue() {
    _syncQueue = []
  }

  function _runNextQueued() {
    if (_syncQueue.length === 0 || actionProcess.running) return
    var item = _syncQueue[0]
    _syncQueue = _syncQueue.slice(1)
    // A queued action was confirmed against a specific folder pair. If the
    // entry was edited or removed meanwhile, the confirmation no longer
    // applies and the stale request is dropped.
    var entry = root.entryFor(item.id)
    if (!entry || String(item.fp || "") !== _entryFingerprint(entry)) {
      root.queueItemDropped(item.id)
      root._runNextQueued()
      return
    }
    // Timer-driven work must not run after the folder was paused.
    if (item.auto === true && entry.enabled !== true) {
      root.queueItemDropped(item.id)
      root._runNextQueued()
      return
    }
    // The engine re-verifies these paths against its own config, so a stale
    // UI status cannot smuggle a changed folder pair into the sync.
    var expectArgs = String(item.local || "") !== "" && String(item.remote || "") !== ""
      ? ["--expect-local", String(item.local), "--expect-remote", String(item.remote)]
      : []
    if (item.action === "resync") {
      var args = ["resync", "--entry", item.id].concat(expectArgs)
      if (item.enable === true) args.push("--enable")
      runAction("resync", args)
    } else if (item.action === "force") {
      runAction("force", ["sync", "--force", "--entry", item.id].concat(expectArgs))
    } else {
      var syncArgs = ["sync", "--entry", item.id].concat(expectArgs)
      if (item.auto === true) syncArgs.push("--auto")
      runAction("sync", syncArgs)
    }
  }

  function resyncEntryNow(entryId, enable) {
    _enqueueSync(String(entryId), "resync", enable === true)
  }

  function forceEntryNow(entryId) {
    _enqueueSync(String(entryId), "force", false)
  }

  function entryFor(id) {
    var list = Model.entriesOf(status)
    for (var i = 0; i < list.length; i++) {
      if (list[i].id === id) return list[i]
    }
    return root.entry
  }

  function setEnabled(entryId, value) {
    _disabledEntryId = value === false ? String(entryId) : ""
    return runAction("enable", ["config", "set", "--entry", String(entryId), "--enabled", value ? "true" : "false"])
  }

  function stopSync() {
    return runAction("stop", ["stop"])
  }

  function installRclone() {
    return runAction("install-rclone", ["install-rclone"])
  }

  function disconnectAccount() {
    return runAction("disconnect", ["disconnect"])
  }

  function loginAccount() {
    // A pending OAuth waits for the browser callback forever. Clicking again
    // cancels it and starts a fresh attempt with a new state token.
    if (actionProcess.running && _actionName === "login") {
      _loginRestarting = true
      actionProcess.running = false
      return true
    }
    return runAction("login", ["login"])
  }

  function copyLoginUrl() {
    if (root.loginUrl !== "") Quickshell.execDetached(["wl-copy", root.loginUrl])
  }

  function pickFolder(title) {
    _pickTarget = "drive"
    _startPicker(title)
  }

  function pickFolderForAdd(title) {
    _pickTarget = "add"
    _startPicker(title)
  }

  function pickFolderForEdit(title) {
    _pickTarget = "edit"
    _startPicker(title)
  }

  function _startPicker(title) {
    if (folderPicker.running) return
    folderPicker.command = ["omarchy", "file", "select", "--title", String(title || "Select folder"), "--directory"]
    folderPicker.running = true
  }

  function openFolder() {
    if (root.entry === null || String(root.entry.local || "") === "") return
    Quickshell.execDetached(["xdg-open", String(root.entry.local)])
  }

  function openFolderFor(entryId) {
    var item = root.entryFor(entryId)
    if (!item || String(item.local || "") === "") return
    Quickshell.execDetached(["xdg-open", String(item.local)])
  }

  // Fast config actions run on their own process so they stay available
  // while a long sync/resync occupies actionProcess.
  readonly property var _quickActions: ["add", "remove", "enable", "enable-all", "settings", "save", "stop", "disconnect"]

  function runAction(action, args) {
    var quick = _quickActions.indexOf(String(action)) >= 0
    var proc = quick ? quickProcess : actionProcess
    if (proc.running) return
    var atEntry = args.indexOf("--entry")
    var pendingId = atEntry >= 0
      ? String(args[atEntry + 1])
      : String(args[args.length - 2] || args[1] || "entry-0")
    lastAction = String(action)
    lastActionError = ""
    if (quick) {
      quickRunning = true
      _quickName = String(action)
      _quickOutput = ""
      _quickPendingEntryId = pendingId
    } else {
      actionRunning = true
      _actionName = String(action)
      _actionOutput = ""
      _pendingEntryId = pendingId
    }
    if (["sync", "resync", "force"].indexOf(String(action)) >= 0) {
      var at = args.indexOf("--entry")
      _activeSyncId = at >= 0 ? String(args[at + 1]) : ""
    }
    proc.command = ["python3", enginePath].concat(args)
    proc.running = true
  }

  function _finishAction(kind, exitCode) {
    var quick = kind === "quick"
    var name = quick ? _quickName : _actionName
    var raw = String(quick ? _quickOutput : _actionOutput || "")
    var parsed = Model.parseAction(raw)
    var ok = exitCode === 0 && parsed.ok
    var error = parsed.error
    if (!ok && error === "") {
      error = exitCode === 3 ? "resync required" : ("exit code " + exitCode)
    }
    if (quick) quickRunning = false
    else actionRunning = false
    if (["sync", "resync", "force"].indexOf(name) >= 0) _activeSyncId = ""
    if (name === "disconnect" && ok) _syncQueue = []
    if (name === "remove") {
      if (ok && _removedEntryId !== "") {
        var kept = []
        for (var i = 0; i < _syncQueue.length; i++) {
          if (_syncQueue[i].id !== _removedEntryId) kept.push(_syncQueue[i])
        }
        _syncQueue = kept
      }
      _removedEntryId = ""
    }
    if (name === "enable" && ok && _disabledEntryId !== "") {
      var keptAuto = []
      for (var i = 0; i < _syncQueue.length; i++) {
        var q = _syncQueue[i]
        if (!(q.id === _disabledEntryId && q.auto === true)) keptAuto.push(q)
      }
      _syncQueue = keptAuto
      _disabledEntryId = ""
    }
    lastAction = name
    lastActionError = ok ? "" : error
    if (name === "add") {
      var list = Model.entriesOf(root.status)
      var last = null
      for (var i = 0; i < list.length; i++) last = list[i]
      if (last && last.id) root.activeEntryId = String(last.id)
    }
    if (!parsed.skipped) root.actionFinished(name, ok, error)
    if (name === "enable-all" && root._pendingEnableAllSync) {
      root._pendingEnableAllSync = false
      if (ok) {
        root.syncAllEntries()
        return
      }
    }
    if (name === "enable" && root._pendingEnableSyncId !== "") {
      var queuedId = root._pendingEnableSyncId
      root._pendingEnableSyncId = ""
      if (ok) {
        root.syncEntryNow(queuedId)
        return
      }
    }
    if (root._syncQueue.length > 0) {
      root._runNextQueued()
      return
    }
    root.delayedRefresh.restart()
  }

  Timer {
    id: openRefresh
    interval: 2500
    repeat: true
    running: root.panelOpen
    onTriggered: root.refresh()
  }

  Timer {
    id: closedRefresh
    interval: 20000
    repeat: true
    running: !root.panelOpen
    onTriggered: root.refresh()
  }

  Timer {
    id: delayedRefresh
    interval: 1200
    repeat: false
    onTriggered: root.refresh()
  }

  Timer {
    id: startupSync
    interval: 15000
    repeat: false
    running: root.autoEnabled && !root._autoStarted && root.status.syncOnStart !== false
    onTriggered: {
      root._autoStarted = true
      var entry = root.entry
      var state = entry ? entry.state : {}
      var last = Number(state.lastSuccessAt || 0)
      if (Math.floor(Date.now() / 1000) - last > 60) root.syncEntryNow(String(entry ? entry.id : "entry-0"), true)
    }
  }

  Timer {
    id: autoSync
    interval: Math.max(60, root.autoIntervalSec) * 1000
    repeat: true
    running: root.autoEnabled
    onTriggered: root.runAutoSyncs()
  }

  function runAutoSyncs() {
    var list = Model.entriesOf(status)
    for (var i = 0; i < list.length; i++) {
      var item = list[i]
      if (item.enabled !== true || item.initialized !== true) continue
      if (item.running === true) continue
      root.syncEntryNow(String(item.id), true)
    }
  }

  onAutoEnabledChanged: if (!autoEnabled) root._autoStarted = false

  Component.onCompleted: refresh()

  Process {
    id: folderPicker
    running: false
    command: []
    stdout: StdioCollector { id: pickerStdout; waitForEnd: true }
    stderr: StdioCollector { id: pickerStderr; waitForEnd: true }
    onExited: function(exitCode) {
      var path = ""
      var lines = String(pickerStdout.text || "").split("\n")
      for (var i = lines.length - 1; i >= 0; i--) {
        var line = lines[i].trim()
        if (line !== "") { path = line; break }
      }
      if (exitCode !== 0 || path === "" || path.charAt(0) !== "/") return
      if (root._pickTarget === "drive") {
        runAction("add", ["entries", "quick-add", "--local", path])
      } else {
        var target = root._pickTarget
        root._pickTarget = "drive"
        root.folderPicked(target, path)
      }
    }
  }

  Process {
    id: statusProcess
    running: false
    command: []
    stdout: StdioCollector { id: statusStdout; waitForEnd: true; onStreamFinished: root._statusOutput = text }
    stderr: StdioCollector { id: statusStderr; waitForEnd: true }
    onExited: function(exitCode) {
      var raw = String(statusStdout.text || root._statusOutput || "")
      if (exitCode === 0 && raw.trim() !== "") {
        root.status = Model.parseStatus(raw)
        root.statusLoaded()
      }
      if (root._refreshQueued) root.refresh()
    }
  }

  Process {
    id: actionProcess
    running: false
    command: []
    stdout: StdioCollector { id: actionStdout; waitForEnd: true; onStreamFinished: root._actionOutput = text }
    stderr: StdioCollector { id: actionStderr; waitForEnd: true }
    onExited: function(exitCode) {
      if (root._loginRestarting && root._actionName === "login") {
        root._loginRestarting = false
        root.lastActionError = ""
        root.actionRunning = false
        root.loginAccount()
        return
      }
      root._finishAction("main", exitCode)
    }
  }

  Process {
    id: quickProcess
    running: false
    command: []
    stdout: StdioCollector { id: quickStdout; waitForEnd: true; onStreamFinished: root._quickOutput = text }
    stderr: StdioCollector { id: quickStderr; waitForEnd: true }
    onExited: function(exitCode) {
      root._finishAction("quick", exitCode)
    }
  }
}
