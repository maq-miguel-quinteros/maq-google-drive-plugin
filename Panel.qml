import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import Quickshell
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "Model.js" as Model

Panel {
  id: root
  moduleName: "io.github.maq-miguel-quinteros.maq-google-drive-plugin"
  ipcTarget: "io.github.maq-miguel-quinteros.maq-google-drive-plugin"
  manageIpc: false

  readonly property Item panelFlick: panel.loadedContent ? panel.loadedContent.panelFlick : null
  readonly property Item localField: panel.loadedContent ? panel.loadedContent.localField : null
  readonly property Item remoteField: panel.loadedContent ? panel.loadedContent.remoteField : null

  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  readonly property color foreground: bar ? bar.foreground : Commons.Color.foreground
  readonly property color urgent: bar ? bar.urgent : Commons.Color.urgent
  readonly property color dim: Qt.darker(foreground, 1.55)
  readonly property string fontFamily: bar ? bar.fontFamily : Style.font.family

  property bool formOpen: false
  property bool statusReady: false
  property string formError: ""
  property string notice: ""
  property bool confirmStartOpen: false
  property bool confirmResyncOpen: false
  property bool confirmForceOpen: false
  property bool confirmRemoveOpen: false
  property bool confirmDisconnectOpen: false
  property string pendingRemoveId: ""
  property string pendingStartId: ""

  property string draftLocal: "~/GoogleDrive"
  property string draftRemote: "/"
  property string draftMode: "newer"

  property bool addOpen: false
  property string draftAddLocal: ""
  property string draftAddRemote: "/"
  property string draftAddMode: "newer"

  property string formMode: "folder"
  property string draftSettingsInterval: "5"
  property bool draftSettingsOnStart: true

  readonly property bool formVisible: formOpen || addOpen
  readonly property bool anyEnabled: {
    var list = syncService.entries || []
    for (var i = 0; i < list.length; i++) {
      if (list[i].enabled === true) return true
    }
    return false
  }
  readonly property bool anyPendingFirstSync: {
    var list = syncService.entries || []
    for (var i = 0; i < list.length; i++) {
      if (list[i].initialized !== true) return true
    }
    return false
  }
  readonly property bool dialogOpen: confirmStartOpen || confirmResyncOpen || confirmForceOpen || confirmRemoveOpen || confirmDisconnectOpen
  readonly property string actionError: syncService.lastActionError !== "" && syncService.lastAction !== "save"
    ? syncService.lastActionError
    : syncService.lastError
  readonly property bool showError: !formVisible && !root.addOpen && (syncService.hasError || actionError !== "")
  readonly property bool loginPending: syncService.actionRunning && syncService.lastAction === "login"
  readonly property bool installPending: syncService.actionRunning && syncService.lastAction === "install-rclone"
  readonly property string errorText: Model.isForceable(syncService.status) ? strings.t("error.tooManyDeletes") : actionError
  readonly property string statusText: strings.t("status." + syncService.phase)
  readonly property string messageText: {
    if (root.loginPending) return strings.t("loginWaiting")
    if (root.installPending) return strings.t("rcloneInstalling")
    if (root.showError && root.errorText !== "") return root.errorText
    if (root.notice !== "") return root.notice
    if (syncService.running) return strings.t("status.syncing")
    return ""
  }
  readonly property bool messageIsError: root.showError && root.errorText !== ""
  readonly property string metaText: {
    if (!syncService.configured) return strings.t("status.notConfigured")
    if (syncService.hasError) return strings.t("status.error")
    if (!syncService.initialized) return strings.t("status.resyncNeeded")
    var parts = []
    if (!syncService.enabled) parts.push(strings.t("status.disabled"))
    parts.push(strings.t("lastSyncShort") + ": " + Model.relativeTime(syncService.status.state.lastSuccessAt, Date.now(), strings.t, Commons.I18n.formatNumber))
    var next = syncService.enabled && Number(syncService.status.nextRunAt || 0) > 0
      ? Model.untilTime(syncService.status.nextRunAt, Date.now(), strings.t, Commons.I18n.formatNumber)
      : strings.t("never")
    parts.push(strings.t("nextSyncShort") + ": " + next)
    if (syncService.running) {
      var progress = Number(syncService.status.state.progress || 0)
      if (progress > 0) parts.push(Commons.I18n.formatNumber(Math.round(progress * 100)) + "%")
    }
    return parts.join(" · ")
  }
  readonly property string detailText: {
    if (!syncService.configured) return ""
    var email = String(syncService.config.email || "")
    return email
  }
  readonly property string tooltipText: {
    if (!syncService.configured) return strings.t("status.notConfigured")
    if (syncService.running) return strings.t("status.syncing")
    if (syncService.hasError) return strings.t("status.error") + (syncService.lastError ? ": " + syncService.lastError : "")
    if (!syncService.initialized) return strings.t("status.resyncNeeded")
    if (!syncService.enabled) return strings.t("status.disabled")
    return strings.t("lastSync") + " " + Model.relativeTime(syncService.status.state.lastSuccessAt, Date.now(), strings.t, Commons.I18n.formatNumber)
  }
  readonly property var logLines: syncService.status.logTail.slice(-7)
  readonly property var driveEntries: (syncService.entries || []).filter(function(e) { return e.driveRoot === true })
  readonly property var localEntries: (syncService.entries || []).filter(function(e) { return e.driveRoot !== true })

  Commons.Translations { id: strings; directory: Qt.resolvedUrl("i18n") }

  function resetDrafts() {
    var config = syncService.config || {}
    draftLocal = String(config.local || "~/GoogleDrive")
    draftRemote = Model.folderFromRemote(config.remote)
    draftMode = String(config.resyncMode || "newer")
  }

  function openForm() {
    formMode = "folder"
    resetDrafts()
    formError = ""
    formOpen = true
    focusForm()
  }

  function focusForm() {
    Qt.callLater(function() {
      var field = root.localField
      if (field) {
        field.forceActiveFocus()
        field.selectAll()
      }
    })
  }

  function closeForm() {
    formOpen = false
    formError = ""
    if (panel.loadedContent) panel.loadedContent.forceActiveFocus()
  }

  function saveForm() {
    var local = String(draftLocal || "").trim()
    var remote = String(draftRemote || "").trim()
    if (local === "") {
      formError = strings.t("error.localRequired")
      return
    }
    if (String(Model.driveRemoteFromFolder(draftRemote)) === "") {
      formError = strings.t("error.remoteRequired")
      return
    }
    formError = ""
    syncService.saveConfig(local, Model.driveRemoteFromFolder(draftRemote), draftMode, syncService.activeEntryId)
  }

  function openAddForm() {
    draftAddLocal = ""
    draftAddRemote = ""
    draftAddMode = "newer"
    formError = ""
    addOpen = true
  }

  function closeAddForm() {
    addOpen = false
    formError = ""
  }

  function saveAdd() {
    var local = String(draftAddLocal || "").trim()
    var remote = String(draftAddRemote || "").trim()
    if (local === "") {
      formError = strings.t("error.localRequired")
      return
    }
    if (String(Model.driveRemoteFromFolder(draftAddRemote)) === "") {
      formError = strings.t("error.remoteRequired")
      return
    }
    formError = ""
    syncService.addEntry(local, Model.driveRemoteFromFolder(draftAddRemote), draftAddMode, 50)
    addOpen = false
  }

  function openSettings() {
    formMode = "global"
    draftSettingsInterval = String(Math.max(1, Math.round(Number(syncService.status.intervalSec || 300) / 60)))
    draftSettingsOnStart = syncService.status.syncOnStart !== false
    formError = ""
    formOpen = true
  }

  function saveSettings() {
    var minutes = parseInt(String(draftSettingsInterval || ""), 10)
    if (!isFinite(minutes) || minutes < 1 || minutes > 1440) {
      formError = strings.t("error.interval")
      return
    }
    formError = ""
    syncService.setSettings(minutes, draftSettingsOnStart)
  }

  function showNotice(text) {
    notice = String(text || "")
    noticeTimer.restart()
  }

  function confirmStart() {
    confirmStartOpen = false
    var id = pendingStartId || String(syncService.activeEntryId)
    pendingStartId = ""
    syncService.resyncEntryNow(id, true)
  }

  function confirmResync() {
    confirmResyncOpen = false
    syncService.resyncEntryNow(syncService.activeEntryId, false)
  }

  function confirmForce() {
    confirmForceOpen = false
    syncService.forceEntryNow(syncService.activeEntryId)
  }

  function confirmRemove() {
    var removed = pendingRemoveId
    confirmRemoveOpen = false
    pendingRemoveId = ""
    formOpen = false
    formError = ""
    var list = syncService.entries || []
    var next = ""
    for (var i = 0; i < list.length; i++) {
      if (String(list[i].id) !== removed) {
        next = String(list[i].id)
        break
      }
    }
    // No folder left: the setup form will create entry-0 again.
    syncService.activeEntryId = next || "entry-0"
    syncService.removeEntry(removed)
  }

  function confirmDisconnect() {
    confirmDisconnectOpen = false
    formOpen = false
    formError = ""
    syncService.activeEntryId = "entry-0"
    syncService.disconnectAccount()
  }

  function globalPlayPause() {
    if (syncService.quickRunning) return
    if ((syncService.entries || []).length === 0) return
    if (root.anyEnabled) {
      syncService.setAllEnabled(false)
      syncService.clearSyncQueue()
    } else {
      syncService.enableAllAndSync()
    }
  }

  function confirmMessage() {
    if (confirmStartOpen) {
      var pending = pendingStartId ? syncService.entryFor(pendingStartId) : null
      var pendingLocal = pending ? String(pending.local || "") : String(syncService.config.local || "")
      var pendingRemote = pending ? String(pending.remote || "") : String(syncService.config.remote || "")
      return strings.t("confirmStartMessage").arg(pendingLocal).arg(Model.folderFromRemote(pendingRemote))
    }
    if (confirmResyncOpen) return strings.t("confirmResyncMessage")
    if (confirmRemoveOpen) {
      var item = syncService.entryFor(pendingRemoveId)
      return strings.t("confirmRemoveMessage").arg(String((item && item.local) || ""))
    }
    if (confirmDisconnectOpen) return strings.t("confirmDisconnectMessage")
    return strings.t("confirmForceMessage")
  }

  function confirmTitle() {
    if (confirmStartOpen) return strings.t("confirmStartTitle")
    if (confirmResyncOpen) return strings.t("confirmResyncTitle")
    if (confirmRemoveOpen) return strings.t("confirmRemoveTitle")
    if (confirmDisconnectOpen) return strings.t("confirmDisconnectTitle")
    return strings.t("confirmForceTitle")
  }

  onOpenedChanged: if (opened) {
    syncService.refresh()
    if (statusReady) {
      // With no folders we still open the normal view, not the form.
      formOpen = false
      addOpen = false
    }
  }

  Service {
    id: syncService
    panelOpen: root.opened
  }

  Connections {
    target: syncService
    function onStatusLoaded() {
      root.statusReady = true
    }
    function onFolderPicked(target, path) {
      if (target === "add") {
        root.draftAddLocal = String(path)
        var parts = String(path).replace(/\/+$/, "").split("/")
        root.draftAddRemote = parts[parts.length - 1] || ""
        root.formError = ""
        root.addOpen = true
      } else if (target === "edit") {
        root.draftLocal = String(path)
      }
    }
    function onActionFinished(action, ok, error) {
      if (action === "save" || action === "settings") {
        if (ok) {
          root.formOpen = false
          root.formError = ""
          root.showNotice(strings.t("settingsSaved"))
        } else {
          root.formError = error
        }
      } else if (action === "resync" || action === "sync" || action === "force") {
        if (ok) root.showNotice(strings.t("syncComplete"))
      } else if (action === "disconnect") {
        if (ok) {
          root.formOpen = false
          root.showNotice(strings.t("accountDisconnected"))
        } else {
          root.formOpen = true
          root.formError = error
        }
      } else if (action === "login") {
        if (ok) root.showNotice(strings.t("loginComplete"))
        else root.showNotice(strings.t("loginFailed") + ": " + error)
      } else if (action === "install-rclone") {
        if (ok) root.showNotice(strings.t("rcloneInstalled"))
        else root.showNotice(strings.t("installFailed") + ": " + error)
      }
    }
    function onQueueItemDropped(id) {
      root.showNotice(strings.t("syncQueueDropped"))
    }
  }

  Timer {
    id: noticeTimer
    interval: 3000
    repeat: false
    onTriggered: root.notice = ""
  }

  ShellIpc {
    target: root.ipcTarget
    function open(): void { root.open() }
    function close(): void { root.close() }
    function show(): void { root.open() }
    function hide(): void { root.close() }
    function toggle(): void { root.toggle() }
    function refresh(): string { syncService.refresh(); return "ok" }
    function sync(): string { syncService.syncAllEntries(); return "ok" }
    function resync(): string { syncService.resyncEntryNow(syncService.activeEntryId, false); return "ok" }
    function login(): string { syncService.loginAccount(); return "ok" }
    function status(): string { return String(syncService.phase) }
  }

  BarIconButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    text: "\u{F02B6}"
    active: syncService.running
    tooltipText: root.tooltipText
    onPressed: function(buttonCode) {
      if (buttonCode === Qt.RightButton) syncService.refresh()
      else if (buttonCode === Qt.MiddleButton) syncService.syncAllEntries()
      else root.toggle()
    }

    Rectangle {
      visible: syncService.hasError
      width: Math.max(3, Style.space(4))
      height: width
      radius: width / 2
      color: root.urgent
      anchors.right: parent.right
      anchors.top: parent.top
      anchors.rightMargin: Style.space(3)
      anchors.topMargin: Style.space(3)
    }
  }

  KeyboardPanel {
    id: panel
    anchorItem: button
    owner: root
    bar: root.bar
    open: root.opened
    yielding: syncService.pickingFolder
    focusTarget: panel.loadedContent
    contentWidth: panel.fittedContentWidth(Style.space(380))
    contentHeight: panel.fittedContentHeight(panel.loadedContentHeight, Style.space(600))

    content: PanelKeyCatcher {
      id: keyCatcher
      property alias panelFlick: panelFlick
      property alias localField: localField
      property alias remoteField: remoteField
      implicitHeight: column.implicitHeight + Style.space(2)
      anchors.fill: parent
      blocked: root.formVisible || root.dialogOpen

      onMoveRequested: function(dx, dy) {
        if (panelFlick && dy !== 0) {
          var maxY = Math.max(0, panelFlick.contentHeight - panelFlick.height)
          panelFlick.contentY = Math.max(0, Math.min(maxY, panelFlick.contentY + dy * Style.space(36)))
        }
      }
      onCloseRequested: {
        if (root.formOpen) root.closeForm()
        else if (root.addOpen) root.closeAddForm()
        else root.close()
      }
      onTabRequested: function(direction) { root.switchPanel(direction) }
      onTextKey: function(t) {
        if (root.formVisible) return
        if (t === "s" || t === "S") syncService.syncAllEntries()
        else if (t === "r" || t === "R") syncService.refresh()
        else if (t === "e" || t === "E") root.globalPlayPause()
        else if (t === "o" || t === "O") syncService.openFolder()
        else if (t === "a" || t === "A") {
          if (!syncService.accountConnected) return
          if ((syncService.entries || []).length === 0) root.openAddForm()
          else root.openForm()
        }
      }

      Flickable {
        id: panelFlick
        anchors.fill: parent
        contentWidth: width
        contentHeight: Math.max(column.implicitHeight + Style.space(2), height)
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        flickableDirection: Flickable.VerticalFlick
        interactive: contentHeight > height
        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

        Column {
          id: column
          width: panelFlick.width
          spacing: Style.space(12)

          Column {
            width: parent.width
            spacing: Style.space(2)

            PanelHero {
              width: parent.width
              title: strings.t("title")
              meta: root.metaText
              foreground: root.foreground
              fontFamily: root.fontFamily
              iconOpacity: syncService.running ? 1.0 : (syncService.hasError ? 0.65 : 0.9)
              iconComponent: Component {
                Text {
                  textFormat: Text.PlainText
                  text: "\u{F02B6}"
                  color: syncService.hasError ? root.urgent : root.foreground
                  font.family: root.fontFamily
                  font.pixelSize: Style.font.display
                }
              }
              trailingControl: Component {
                RowLayout {
                  spacing: Style.space(4)

                  PanelActionButton {
                    visible: syncService.configured
                    iconText: root.anyEnabled ? "\u{F04DB}" : "\u{F040A}"
                    tooltipText: (root.anyEnabled ? strings.t("pauseAll") : strings.t("syncAll")) + (syncService.syncQueueCount > 0 ? " · " + syncService.syncQueueCount : "")
                    foreground: root.foreground
                    hoverColor: root.urgent
                    fontFamily: root.fontFamily
                    enabled: !syncService.quickRunning && !root.anyPendingFirstSync
                    onClicked: root.globalPlayPause()

                    Rectangle {
                      visible: syncService.syncQueueCount > 0
                      anchors.right: parent.right
                      anchors.bottom: parent.bottom
                      width: Style.space(14)
                      height: width
                      radius: width / 2
                      color: root.dim
                      Text {
                        anchors.centerIn: parent
                        text: String(syncService.syncQueueCount)
                        color: root.foreground
                        font.family: root.fontFamily
                        font.pixelSize: Style.font.caption
                      }
                    }
                  }

                  PanelActionButton {
                    visible: syncService.accountConnected
                    iconText: "\u{F0493}"
                    tooltipText: strings.t("settings")
                    foreground: root.foreground
                    fontFamily: root.fontFamily
                    onClicked: root.openSettings()
                  }
                }
              }
            }

            Text {
              visible: syncService.configured && !root.formVisible && root.detailText !== ""
              anchors.left: parent.left
              anchors.leftMargin: Style.heroTitleInset(0)
              anchors.right: parent.right
              textFormat: Text.PlainText
              text: root.detailText
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
              elide: Text.ElideRight
            }
          }

          Column {
            visible: !syncService.rcloneInstalled && !root.formVisible && !root.addOpen
            width: parent.width
            spacing: Style.space(6)

            Text {
              width: parent.width
              textFormat: Text.PlainText
              text: strings.t("rcloneMissing") + "\n" + strings.t("rcloneMissingHelp")
              color: root.urgent
              font.family: root.fontFamily
              font.pixelSize: Style.font.bodySmall
              wrapMode: Text.WordWrap
            }

            Button {
              width: parent.width
              text: root.installPending ? strings.t("rcloneInstalling") : strings.t("installRclone")
              iconText: "\u{F01B4}"
              enabled: !syncService.actionRunning || root.installPending
              foreground: root.foreground
              fontFamily: root.fontFamily
              onClicked: syncService.installRclone()
            }
          }

          // ---------------------------------------------------------- setup
          Column {
            visible: root.formOpen
            width: parent.width
            spacing: Style.space(8)

            Text {
              width: parent.width
              textFormat: Text.PlainText
              text: syncService.configured ? strings.t("settings") : strings.t("configureTitle")
              color: root.foreground
              font.family: root.fontFamily
              font.pixelSize: Style.font.body
              font.bold: true
            }

            Text {
              visible: !syncService.configured
              width: parent.width
              textFormat: Text.PlainText
              text: strings.t("configureHelp")
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.bodySmall
              wrapMode: Text.WordWrap
            }

            RowLayout {
              visible: root.formMode === "global"
              width: parent.width
              spacing: Style.space(8)

              Text {
                textFormat: Text.PlainText
                text: strings.t("interval")
                color: root.dim
                font.family: root.fontFamily
                font.pixelSize: Style.font.caption
              }

              TextField {
                id: settingsIntervalField
                Layout.preferredWidth: Style.space(70)
                text: root.draftSettingsInterval
                horizontalAlignment: TextInput.AlignHCenter
                foreground: root.foreground
                validator: IntValidator { bottom: 1; top: 1440 }
                onTextChanged: if (text !== root.draftSettingsInterval) root.draftSettingsInterval = text
                onAccepted: root.saveSettings()
                Keys.onEscapePressed: root.closeForm()
              }

              Text {
                textFormat: Text.PlainText
                text: strings.t("minutes")
                color: root.dim
                font.family: root.fontFamily
                font.pixelSize: Style.font.caption
              }
            }

            RowLayout {
              visible: root.formMode === "global"
              width: parent.width
              spacing: Style.space(8)

              Text {
                Layout.fillWidth: true
                textFormat: Text.PlainText
                text: strings.t("syncOnStart")
                color: root.dim
                font.family: root.fontFamily
                font.pixelSize: Style.font.bodySmall
                wrapMode: Text.WordWrap
              }

              ToggleSwitch {
                checked: root.draftSettingsOnStart
                foreground: root.foreground
                onToggled: root.draftSettingsOnStart = !root.draftSettingsOnStart
              }
            }

            Column {
              visible: root.formMode === "global" && syncService.accountConnected
              width: parent.width
              spacing: Style.space(6)

              PanelSeparator { foreground: root.foreground }

              Text {
                width: parent.width
                textFormat: Text.PlainText
                text: strings.t("disconnectHelp")
                color: root.dim
                font.family: root.fontFamily
                font.pixelSize: Style.font.bodySmall
                wrapMode: Text.WordWrap
              }

              Button {
                width: parent.width
                text: strings.t("disconnectAccount")
                iconText: "\u{F2F5}"
                enabled: !syncService.quickRunning
                foreground: root.urgent
                fontFamily: root.fontFamily
                onClicked: root.confirmDisconnectOpen = true
              }
            }

            Text {
              visible: root.formMode === "folder"
              width: parent.width
              textFormat: Text.PlainText
              text: strings.t("localFolder")
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
            }

            RowLayout {
              visible: root.formMode === "folder"
              width: parent.width
              spacing: Style.space(4)

              TextField {
                id: localField
                Layout.fillWidth: true
                text: root.draftLocal
                placeholderText: strings.t("localHint")
                foreground: root.foreground
                onTextChanged: if (text !== root.draftLocal) root.draftLocal = text
                onAccepted: root.saveForm()
                Keys.onEscapePressed: root.closeForm()
              }

              PanelActionButton {
                iconText: "\u{F07B7}"
                tooltipText: strings.t("chooseLocalFolder")
                foreground: root.foreground
                fontFamily: root.fontFamily
                onClicked: syncService.pickFolderForEdit(strings.t("chooseLocalFolder"))
              }
            }

            Text {
              visible: root.formMode === "folder"
              width: parent.width
              textFormat: Text.PlainText
              text: strings.t("remoteFolder")
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
            }

            TextField {
              id: remoteField
              visible: root.formMode === "folder"
              width: parent.width
              text: root.draftRemote
              placeholderText: strings.t("remoteHint")
              foreground: root.foreground
              onTextChanged: if (text !== root.draftRemote) root.draftRemote = text
              onAccepted: root.saveForm()
              Keys.onEscapePressed: root.closeForm()
            }

            Text {
              visible: root.formMode === "folder"
              width: parent.width
              textFormat: Text.PlainText
              text: strings.t("resyncMode")
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
            }

            RowLayout {
              visible: root.formMode === "folder"
              width: parent.width
              spacing: Style.space(6)

              Button {
                Layout.fillWidth: true
                text: strings.t("mode.newer")
                selected: root.draftMode === "newer"
                fontSize: Style.font.bodySmall
                foreground: root.foreground
                fontFamily: root.fontFamily
                tooltipText: strings.t("mode.newer.help")
                onClicked: root.draftMode = "newer"
              }
              Button {
                Layout.fillWidth: true
                text: strings.t("mode.local")
                selected: root.draftMode === "path1"
                fontSize: Style.font.bodySmall
                foreground: root.foreground
                fontFamily: root.fontFamily
                tooltipText: strings.t("mode.local.help")
                onClicked: root.draftMode = "path1"
              }
              Button {
                Layout.fillWidth: true
                text: strings.t("mode.remote")
                selected: root.draftMode === "path2"
                fontSize: Style.font.bodySmall
                foreground: root.foreground
                fontFamily: root.fontFamily
                tooltipText: strings.t("mode.remote.help")
                onClicked: root.draftMode = "path2"
              }
            }

            Text {
              visible: root.formError !== ""
              width: parent.width
              textFormat: Text.PlainText
              text: root.formError
              color: root.urgent
              font.family: root.fontFamily
              font.pixelSize: Style.font.bodySmall
              wrapMode: Text.WordWrap
            }

            RowLayout {
              width: parent.width
              spacing: Style.space(6)

              Button {
                Layout.fillWidth: true
                text: strings.t("save")
                iconText: "\u{F0193}"
                enabled: !syncService.quickRunning
                foreground: root.foreground
                fontFamily: root.fontFamily
                onClicked: {
                  if (root.formMode === "global") root.saveSettings()
                  else root.saveForm()
                }
              }

              Button {
                visible: root.formOpen
                text: strings.t("cancel")
                foreground: root.foreground
                fontFamily: root.fontFamily
                onClicked: root.closeForm()
              }
            }

            Button {
              visible: syncService.configured && root.formMode === "folder"
              width: parent.width
              text: strings.t("removeFolder")
              iconText: "\u{F0159}"
              enabled: !syncService.quickRunning
              foreground: root.urgent
              fontFamily: root.fontFamily
              onClicked: {
                root.pendingRemoveId = String(syncService.activeEntryId)
                root.confirmRemoveOpen = true
              }
            }
          }

          // -------------------------------------------------------- running
          Column {
            visible: syncService.configured && !root.formOpen && !root.addOpen
            width: parent.width
            spacing: Style.space(10)

            Text {
              visible: Model.summaryText(syncService.status, strings.t, Commons.I18n.formatNumber) !== "" && !syncService.running
              width: parent.width
              textFormat: Text.PlainText
              text: Model.summaryText(syncService.status, strings.t, Commons.I18n.formatNumber)
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.bodySmall
              wrapMode: Text.WordWrap
            }
          }

          // ---------------------------------------------------------- login
          Column {
            visible: !syncService.accountConnected && syncService.rcloneInstalled && !root.formVisible && !root.addOpen
            width: parent.width
            spacing: Style.space(6)

            Text {
              width: parent.width
              textFormat: Text.PlainText
              text: strings.t("loginHelp")
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.bodySmall
              wrapMode: Text.WordWrap
            }

            Button {
              width: parent.width
              text: root.loginPending ? strings.t("loginRetry") : strings.t("loginAccount")
              enabled: !syncService.actionRunning || root.loginPending
              foreground: root.foreground
              fontFamily: root.fontFamily
              onClicked: syncService.loginAccount()
            }
          }

          // ------------------------------------------------------ login link
          Column {
            visible: syncService.loginUrl !== "" && !syncService.accountConnected && syncService.rcloneInstalled && !root.formVisible && !root.addOpen
            width: parent.width
            spacing: Style.space(6)

            Text {
              width: parent.width
              textFormat: Text.PlainText
              text: strings.t("loginLinkHelp")
              color: root.foreground
              font.family: root.fontFamily
              font.pixelSize: Style.font.bodySmall
              wrapMode: Text.WordWrap
            }

            TextInput {
              width: parent.width
              text: syncService.loginUrl
              readOnly: true
              selectByMouse: true
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
              wrapMode: TextInput.WrapAnywhere
            }

            Button {
              width: parent.width
              text: strings.t("copyLoginLink")
              enabled: !syncService.actionRunning || root.loginPending
              foreground: root.foreground
              fontFamily: root.fontFamily
              onClicked: syncService.copyLoginUrl()
            }
          }

          // ------------------------------------------------------- my drive
          Column {
            visible: syncService.accountConnected && !root.formVisible && !root.addOpen
            width: parent.width
            spacing: Style.space(6)

            Text {
              width: parent.width
              textFormat: Text.PlainText
              text: strings.t("myDrive")
              color: root.foreground
              font.family: root.fontFamily
              font.pixelSize: Style.font.body
              font.bold: true
            }

            Text {
              visible: root.driveEntries.length === 0
              width: parent.width
              textFormat: Text.PlainText
              text: strings.t("myDriveHelp")
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.bodySmall
              wrapMode: Text.WordWrap
            }

            Button {
              visible: root.driveEntries.length === 0
              width: parent.width
              text: strings.t("selectFolder")
              iconText: "\u{F07B7}"
              foreground: root.foreground
              fontFamily: root.fontFamily
              onClicked: syncService.pickFolder(strings.t("selectFolderTitle"))
            }

            Repeater {
              model: root.driveEntries
              delegate: FolderRow {}
            }
          }

          // ------------------------------------------------------ folders
          Column {
            visible: syncService.accountConnected && !root.formVisible && !root.addOpen
            width: parent.width
            spacing: Style.space(8)

            Text {
              width: parent.width
              textFormat: Text.PlainText
              text: strings.t("foldersTitle")
              color: root.foreground
              font.family: root.fontFamily
              font.pixelSize: Style.font.body
              font.bold: true
            }

            Text {
              visible: (syncService.entries || []).length === 0
              width: parent.width
              textFormat: Text.PlainText
              text: strings.t("noFolders")
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.bodySmall
              wrapMode: Text.WordWrap
            }

            Repeater {
              model: root.localEntries
              delegate: FolderRow {}
            }

            Button {
              width: parent.width
              text: strings.t("addFolder")
              enabled: !syncService.quickRunning && syncService.accountConnected
              foreground: root.foreground
              fontFamily: root.fontFamily
              onClicked: syncService.pickFolderForAdd(strings.t("chooseLocalFolder"))
            }
          }

          Column {
            visible: syncService.configured && !root.formVisible && !root.addOpen && syncService.running
            width: parent.width
            spacing: Style.space(6)

            Text {
              width: parent.width
              textFormat: Text.PlainText
              text: [strings.t("status." + syncService.phase),
                     Model.progressText(syncService.status, Commons.I18n.formatNumber),
                     Commons.I18n.formatNumber(Math.round(Math.max(0, Math.min(1, Number(syncService.status.state.progress || 0))) * 100)) + "%",
                     Model.speedText(syncService.status, Commons.I18n.formatNumber),
                     Model.etaText(syncService.status, strings.t, Commons.I18n.formatNumber)].filter(function(value) { return value !== "" }).join(" · ")
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.bodySmall
              elide: Text.ElideRight
            }

            Rectangle {
              width: parent.width
              height: Math.max(Style.space(4), Math.round(Style.spacing.controlHeight * 0.14))
              radius: height / 2
              color: Qt.alpha(root.foreground, 0.15)

              Rectangle {
                width: Math.max(parent.height, parent.width * Math.max(0, Math.min(1, Number(syncService.status.state.progress || 0))))
                height: parent.height
                radius: height / 2
                color: root.foreground

                Behavior on width {
                  NumberAnimation { duration: Style.duration(160); easing.type: Easing.Bezier; easing.bezierCurve: Style.easeOut }
                }
              }
            }
          }

          // -------------------------------------------------------- activity
          Column {
            visible: syncService.configured && !root.formVisible && !root.addOpen
            width: parent.width
            spacing: Style.space(4)

            PanelSeparator { foreground: root.foreground }

            PanelSectionHeader {
              text: strings.t("log")
              foreground: root.foreground
              fontFamily: root.fontFamily
            }

            Text {
              visible: root.logLines.length === 0
              width: parent.width
              textFormat: Text.PlainText
              text: strings.t("noLog")
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
            }

            Repeater {
              model: root.logLines
              Text {
                required property string modelData
                width: column.width
                textFormat: Text.PlainText
                text: modelData
                color: root.dim
                font.family: root.fontFamily
                font.pixelSize: Style.font.caption
                wrapMode: Text.WrapAnywhere
              }
            }
          }

          // ------------------------------------------------------ first run
          Column {
            visible: syncService.configured && root.anyPendingFirstSync && !root.formVisible && !root.addOpen
            width: parent.width
            spacing: Style.space(6)

            Text {
              width: parent.width
              textFormat: Text.PlainText
              text: strings.t("firstRunTitle")
              color: root.foreground
              font.family: root.fontFamily
              font.pixelSize: Style.font.body
              font.bold: true
            }

            Text {
              width: parent.width
              textFormat: Text.PlainText
              text: strings.t("firstRunHelp")
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.bodySmall
              wrapMode: Text.WordWrap
            }

            Text {
              width: parent.width
              textFormat: Text.PlainText
              text: strings.t("firstRunWarning")
              color: root.foreground
              font.family: root.fontFamily
              font.pixelSize: Style.font.bodySmall
              wrapMode: Text.WordWrap
            }
          }

          Text {
            visible: syncService.configured && !root.formVisible && !root.addOpen && !root.anyEnabled
            width: parent.width
            textFormat: Text.PlainText
            text: strings.t("pausedHelp")
            color: root.dim
            font.family: root.fontFamily
            font.pixelSize: Style.font.bodySmall
            wrapMode: Text.WordWrap
          }

          Text {
            visible: syncService.configured && !root.formVisible && !root.addOpen && root.messageText !== ""
            width: parent.width
            textFormat: Text.PlainText
            text: root.messageText
            color: root.messageIsError ? root.urgent : root.foreground
            font.family: root.fontFamily
            font.pixelSize: Style.font.bodySmall
            wrapMode: Text.WordWrap
          }

          Button {
            visible: root.showError && syncService.initialized && syncService.canForce
            text: strings.t("force")
            iconText: "\u{F01B4}"
            enabled: !syncService.actionRunning && !syncService.quickRunning
            foreground: root.urgent
            fontFamily: root.fontFamily
            onClicked: root.confirmForceOpen = true
          }

          Column {
            visible: root.addOpen
            width: parent.width
            spacing: Style.space(8)

            Text {
              width: parent.width
              textFormat: Text.PlainText
              text: strings.t("addFolderTitle")
              color: root.foreground
              font.family: root.fontFamily
              font.pixelSize: Style.font.body
              font.bold: true
            }

            Text {
              width: parent.width
              textFormat: Text.PlainText
              text: strings.t("addFolderHelp")
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.bodySmall
              wrapMode: Text.WordWrap
            }

            Text {
              width: parent.width
              textFormat: Text.PlainText
              text: strings.t("localFolder")
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
            }

            RowLayout {
              width: parent.width
              spacing: Style.space(4)

              TextField {
                id: addLocalField
                Layout.fillWidth: true
                text: root.draftAddLocal
                placeholderText: strings.t("localHint")
                foreground: root.foreground
                onTextChanged: root.draftAddLocal = text
                onAccepted: root.saveAdd()
                Keys.onEscapePressed: root.closeAddForm()
              }

              PanelActionButton {
                iconText: "\u{F07B7}"
                tooltipText: strings.t("chooseLocalFolder")
                foreground: root.foreground
                fontFamily: root.fontFamily
                onClicked: syncService.pickFolderForAdd(strings.t("chooseLocalFolder"))
              }
            }

            Text {
              width: parent.width
              textFormat: Text.PlainText
              text: strings.t("remoteFolder")
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
            }

            TextField {
              id: addRemoteField
              width: parent.width
              text: root.draftAddRemote
              placeholderText: strings.t("remoteHint")
              foreground: root.foreground
              onTextChanged: root.draftAddRemote = text
              onAccepted: root.saveAdd()
              Keys.onEscapePressed: root.closeAddForm()
            }

            Text {
              width: parent.width
              textFormat: Text.PlainText
              text: strings.t("resyncMode")
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
            }

            RowLayout {
              width: parent.width
              spacing: Style.space(6)

              Button {
                Layout.fillWidth: true
                text: strings.t("mode.newer")
                selected: root.draftAddMode === "newer"
                fontSize: Style.font.bodySmall
                foreground: root.foreground
                fontFamily: root.fontFamily
                tooltipText: strings.t("mode.newer.help")
                onClicked: root.draftAddMode = "newer"
              }
              Button {
                Layout.fillWidth: true
                text: strings.t("mode.local")
                selected: root.draftAddMode === "path1"
                fontSize: Style.font.bodySmall
                foreground: root.foreground
                fontFamily: root.fontFamily
                tooltipText: strings.t("mode.local.help")
                onClicked: root.draftAddMode = "path1"
              }
              Button {
                Layout.fillWidth: true
                text: strings.t("mode.remote")
                selected: root.draftAddMode === "path2"
                fontSize: Style.font.bodySmall
                foreground: root.foreground
                fontFamily: root.fontFamily
                tooltipText: strings.t("mode.remote.help")
                onClicked: root.draftAddMode = "path2"
              }
            }

            RowLayout {
              width: parent.width
              spacing: Style.space(6)

              Button {
                Layout.fillWidth: true
                text: strings.t("save")
                iconText: "\u{F0193}"
                enabled: !syncService.quickRunning
                foreground: root.foreground
                fontFamily: root.fontFamily
                onClicked: root.saveAdd()
              }
              Button {
                text: strings.t("cancel")
                foreground: root.foreground
                fontFamily: root.fontFamily
                onClicked: root.closeAddForm()
              }
            }

            Text {
              visible: root.formError !== ""
              width: parent.width
              textFormat: Text.PlainText
              text: root.formError
              color: root.urgent
              font.family: root.fontFamily
              font.pixelSize: Style.font.bodySmall
              wrapMode: Text.WordWrap
            }
          }
        }
      }

      ConfirmDialog {
        id: dialog
        anchors.fill: parent
        z: 20
        opened: root.dialogOpen
        message: root.confirmMessage()
        confirmText: strings.t("confirm")
        cancelText: strings.t("cancel")
        onOpenedChanged: {
          if (opened) {
            selectedIndex = 1
            forceActiveFocus()
          } else if (panel.loadedContent) {
            panel.loadedContent.forceActiveFocus()
          }
        }
        Keys.onPressed: function(event) {
          handleKey(event)
          event.accepted = true
        }
        onCanceled: {
          root.confirmStartOpen = false
          root.confirmResyncOpen = false
          root.confirmForceOpen = false
          root.confirmRemoveOpen = false
          root.confirmDisconnectOpen = false
          root.pendingRemoveId = ""
          root.pendingStartId = ""
        }
        onConfirmed: {
          if (root.confirmStartOpen) root.confirmStart()
          else if (root.confirmResyncOpen) root.confirmResync()
          else if (root.confirmRemoveOpen) root.confirmRemove()
          else if (root.confirmDisconnectOpen) root.confirmDisconnect()
          else root.confirmForce()
        }
      }
    }
  }

  component FolderRow: RowLayout {
    required property var modelData
    width: parent.width
    spacing: Style.space(6)

    Column {
      Layout.fillWidth: true
      Layout.minimumWidth: Style.space(80)
      spacing: Style.space(2)

      Text {
        width: parent.width
        textFormat: Text.PlainText
        text: String(modelData.local || "")
        color: root.foreground
        font.family: root.fontFamily
        font.pixelSize: Style.font.bodySmall
        elide: Text.ElideMiddle
        horizontalAlignment: Text.AlignLeft
      }

      Text {
        width: parent.width
        textFormat: Text.PlainText
        text: "↔  " + Model.folderFromRemote(String(modelData.remote || ""))
        color: root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
        elide: Text.ElideMiddle
        horizontalAlignment: Text.AlignRight
      }
    }

    RowLayout {
      Layout.alignment: Qt.AlignVCenter
      spacing: Style.space(2)

      PanelActionButton {
        iconText: modelData.enabled === true ? "\u{F04DB}" : "\u{F040A}"
        tooltipText: modelData.enabled === true ? strings.t("stopSync") : strings.t("resumeSync")
        foreground: root.foreground
        hoverColor: root.urgent
        fontFamily: root.fontFamily
        enabled: !syncService.quickRunning && modelData.initialized === true
        onClicked: {
          if (modelData.enabled === true) syncService.setEnabled(String(modelData.id), false)
          else syncService.enableAndSync(String(modelData.id))
        }
      }

      PanelActionButton {
        iconText: "\u{F02DA}"
        tooltipText: syncService.queuedSyncIds[String(modelData.id)] ? strings.t("syncQueued") : (modelData.initialized === true ? strings.t("resync") : strings.t("start"))
        foreground: root.foreground
        fontFamily: root.fontFamily
        enabled: !syncService.quickRunning
        onClicked: {
          if (modelData.initialized === true) syncService.resyncEntryNow(String(modelData.id), false)
          else {
            root.pendingStartId = String(modelData.id)
            root.confirmStartOpen = true
          }
        }

        Rectangle {
          visible: syncService.queuedSyncIds[String(modelData.id)] ? true : modelData.initialized !== true
          anchors.right: parent.right
          anchors.bottom: parent.bottom
          width: Style.space(12)
          height: width
          radius: width / 2
          color: syncService.queuedSyncIds[String(modelData.id)] ? root.dim : root.urgent
          Text {
            anchors.centerIn: parent
            text: syncService.queuedSyncIds[String(modelData.id)] ? String(syncService.queuedSyncIds[String(modelData.id)]) : "1"
            color: root.foreground
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
          }
        }
      }

      PanelActionButton {
        iconText: "\u{F0770}"
        tooltipText: strings.t("openFolder")
        foreground: root.foreground
        fontFamily: root.fontFamily
        onClicked: syncService.openFolderFor(String(modelData.id))
      }

      PanelActionButton {
        iconText: "\u{F0219}"
        tooltipText: strings.t("editFolder")
        foreground: root.foreground
        fontFamily: root.fontFamily
        enabled: !syncService.quickRunning
        onClicked: {
          syncService.activeEntryId = String(modelData.id)
          root.openForm()
        }
      }
    }
  }

  component InfoRow: Column {
    property string label: ""
    property string value: ""
    spacing: Style.space(1)
    Text {
      textFormat: Text.PlainText
      text: parent.label
      color: root.dim
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
    }
    Text {
      width: parent.width
      textFormat: Text.PlainText
      text: parent.value
      color: root.foreground
      font.family: root.fontFamily
      font.pixelSize: Style.font.bodySmall
      elide: Text.ElideRight
    }
  }
}
