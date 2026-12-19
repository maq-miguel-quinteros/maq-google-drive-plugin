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

  signal actionFinished(string action, bool ok, string error)
  signal statusLoaded()
  signal folderPicked(string target, string path)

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
  property bool _pendingEnableAllSync: false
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
    return runAction("remove", ["entries", "remove", "--id", String(entryId)])
  }

  function syncEntryNow(entryId) {
    if (actionRunning || Model.isBusy(root.entryFor(entryId))) return
    runAction("sync", ["sync", "--entry", String(entryId)])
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
    if (actionRunning || _syncQueue.length > 0) return
    var list = Model.entriesOf(status)
    var ids = []
    for (var i = 0; i < list.length; i++) {
      if (list[i].initialized === true) ids.push(String(list[i].id))
    }
    if (ids.length === 0) return
    _syncQueue = ids
    _runNextQueued()
  }

  function _runNextQueued() {
    if (_syncQueue.length === 0 || actionProcess.running) return
    var id = _syncQueue.shift()
    runAction("sync", ["sync", "--entry", id])
  }

  function resyncEntryNow(entryId, enable) {
    if (actionRunning || Model.isBusy(root.entryFor(entryId))) return
    var args = ["resync", "--entry", String(entryId)]
    if (enable === true) args.push("--enable")
    runAction("resync", args)
  }

  function forceEntryNow(entryId) {
    if (actionRunning || Model.isBusy(root.entryFor(entryId))) return
    runAction("force", ["sync", "--force", "--entry", String(entryId)])
  }

  function entryFor(id) {
    var list = Model.entriesOf(status)
    for (var i = 0; i < list.length; i++) {
      if (list[i].id === id) return list[i]
    }
    return root.entry
  }

  function setEnabled(entryId, value) {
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
    var pendingId = String(args[args.length - 2] || args[1] || "entry-0")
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
    lastAction = name
    lastActionError = ok ? "" : error
    if (name === "add") {
      var list = Model.entriesOf(root.status)
      var last = null
      for (var i = 0; i < list.length; i++) last = list[i]
      if (last && last.id) root.activeEntryId = String(last.id)
    }
    root.actionFinished(name, ok, error)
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
      if (Math.floor(Date.now() / 1000) - last > 60) root.syncEntryNow(String(entry ? entry.id : "entry-0"))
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
      root.syncEntryNow(String(item.id))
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
