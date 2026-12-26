import QtQuick
import QtQuick.Controls
import Quickshell.Bluetooth
import Quickshell.Io
import qs.Ui
import qs.Commons
import qs.Commons as Commons

// CMF Buds 2 Plus: battery, noise control, equalizer and the rest. The bar
// icon follows BlueZ with no process; budsctl.py talks to the buds only while
// the panel is open.
Panel {
  id: root
  moduleName: "corico.buds"
  ipcTarget: "corico.buds"

  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  Commons.Translations { id: strings; directory: Qt.resolvedUrl("i18n") }

  readonly property string backend: String(Qt.resolvedUrl("budsctl.py")).replace(/^file:\/\//, "")

  // Last answer of `budsctl.py state`.
  property var buds: ({ status: "loading" })
  property string actionError: ""
  property var queue: []
  property bool connecting: false

  readonly property var device: {
    var list = Bluetooth.devices ? Bluetooth.devices.values : []
    var found = null
    for (var i = 0; i < list.length; i++) {
      if (list[i].deviceName !== "CMF Buds 2 Plus" || !list[i].paired) continue
      if (!found || list[i].connected) found = list[i]
    }
    return found
  }
  readonly property bool connected: device !== null && device.connected
  readonly property int barBattery: connected && device.batteryAvailable ? Math.round(device.battery * 100) : -1

  readonly property bool ready: buds.status === "ok"
  readonly property bool cancelling: ready && ["low", "mid", "high", "adaptive"].indexOf(buds.noise) >= 0
  // The level "Cancelling" goes back to.
  property string lastLevel: "adaptive"

  readonly property var noiseModes: ["cancel", "transparency", "off"]
  readonly property var noiseLevels: ["low", "mid", "high", "adaptive"]
  readonly property var eqPresets: ["pop", "rock", "electronic", "vocals", "classical", "custom"]
  readonly property var bassLevels: ["off", "1", "2", "3", "4", "5"]
  readonly property string noiseMode: cancelling ? "cancel" : (ready && buds.noise ? buds.noise : "")
  readonly property string bassValue: ready && buds.bass ? (buds.bass.on ? String(buds.bass.level) : "off") : ""
  readonly property var devices: ready && Array.isArray(buds.devices) ? buds.devices : []
  readonly property var batteries: {
    var out = []
    if (!ready || !buds.battery) return out
    var sides = ["left", "right", "case"]
    for (var i = 0; i < sides.length; i++)
      if (buds.battery[sides[i]]) out.push({ side: sides[i], level: buds.battery[sides[i]].level, charging: buds.battery[sides[i]].charging })
    return out
  }

  // Touch controls: one earbud at a time, and the gesture being changed.
  readonly property var gestureActions: ({
    "double": ["play-pause", "previous", "next", "assistant", "none"],
    "triple": ["previous", "next", "assistant", "none"],
    "hold": ["noise-all", "noise-cancel-transparency", "noise-cancel-off", "noise-transparency-off", "assistant", "none"],
    "double-hold": ["volume-up", "volume-down", "assistant", "none"]
  })
  readonly property var gestureNames: ["double", "triple", "hold", "double-hold"]
  // What is set once and left alone waits folded here.
  property bool advancedOpen: false
  property bool gesturesOpen: false
  property string gestureSide: "left"
  property string editedGesture: ""
  property bool findOpen: false
  readonly property bool ringing: ringProc.running

  signal reveal(Item item)

  // Keyboard cursor: j/k walk the rows, h/l walk the pills.
  property string focusSection: ""
  property int selectedIndex: 0
  property bool cursorActive: false
  // Only the keyboard scrolls the panel after its cursor, never the pointer.
  property bool keyboardMoved: false

  readonly property var visibleSections: {
    if (!ready) return buds.status === "disconnected" ? ["connect"] : []
    var list = []
    if (buds.noise) list.push("mode")
    if (cancelling) list.push("level")
    if (buds.eq) list.push("eq")
    if (buds.eq === "custom" && buds.customEq) list.push("band.bass", "band.mid", "band.treble")
    if (buds.bass) list.push("bass")
    if (typeof buds.latency === "boolean") list.push("latency")
    if (buds.gestures) list.push("touchLock")
    var more = []
    if (buds.codec && buds.codec.available.length > 1) more.push("codec")
    if (typeof buds.spatial === "boolean") more.push("spatial")
    if (typeof buds.inEar === "boolean") more.push("inEar")
    if (typeof buds.dual === "boolean") more.push("dual")
    if (buds.dual === true && devices.length > 0) more.push("device")
    if (more.length > 0) list.push("advanced")
    if (advancedOpen) list = list.concat(more)
    if (buds.gestures && !buds.touchLock) {
      list.push("gestures")
      if (gesturesOpen) {
        list.push("side")
        for (var i = 0; i < gestureNames.length; i++) {
          if (buds.gestures[gestureSide + "-" + gestureNames[i]] === undefined) continue
          list.push("gesture." + gestureNames[i])
          if (editedGesture === gestureNames[i]) list.push("action")
        }
      }
    }
    list.push("find")
    if (findOpen || ringing) list.push(ringing ? "stop" : "ring")
    list.push("disconnect")
    return list
  }
  onVisibleSectionsChanged: clampCursor()

  function options(section) {
    return section === "mode" ? noiseModes : section === "level" ? noiseLevels
      : section === "eq" ? eqPresets : section === "bass" ? bassLevels
      : section === "side" ? ["left", "right"] : section === "ring" ? ["left", "right", "both"]
      : section === "codec" ? (buds.codec ? buds.codec.available : [])
      : section === "device" ? devices.map(function(d) { return d.address })
      : section === "action" ? (gestureActions[editedGesture] || []) : []
  }

  function current(section) {
    return section === "mode" ? noiseMode : section === "level" ? String(buds.noise)
      : section === "eq" ? String(buds.eq) : section === "bass" ? bassValue
      : section === "codec" ? String(buds.codec ? buds.codec.current : "")
      : section === "side" ? gestureSide
      : section === "action" && buds.gestures ? String(buds.gestures[gestureSide + "-" + editedGesture]) : ""
  }

  function optionText(section, value) {
    if (section === "bass" && value !== "off") return Commons.I18n.formatNumber(Number(value))
    if (section === "codec") return value.toUpperCase()
    if (section === "device") {
      var d = deviceFor(value)
      return d ? strings.t(d.self ? "device.this" : d.connected ? "device.on" : "device.off").arg(d.name) : ""
    }
    if (section === "side" || section === "ring") return strings.t(value === "both" ? "find.both" : value)
    return strings.t((section === "mode" || section === "level" ? "noise" : section) + "." + value)
  }

  function choose(section, value) {
    if (!ready || value === undefined) return
    if (section === "mode") {
      if (value === noiseMode) return
      choose("level", value === "cancel" ? lastLevel : value)
    } else if (section === "level") set("noise", value, ["noise", value])
    else if (section === "eq") set("eq", value, ["eq", value])
    else if (section === "bass")
      set("bass", { on: value !== "off", level: value === "off" ? buds.bass.level : Number(value) }, ["bass", value])
    else if (section === "side") gestureSide = value
    else if (section === "device") toggleDevice(value)
    else if (section === "codec") {
      // Changing it cuts the sound for a moment, so not for the one in use.
      if (value !== buds.codec.current)
        set("codec", { current: value, available: buds.codec.available }, ["codec", value])
    }
    else if (section === "action") setGesture(value)
    else if (section === "ring") ring(value)
  }

  function deviceFor(address) {
    return devices.filter(function(d) { return d.address === address })[0] || null
  }

  // This computer has its own Disconnect button below.
  function toggleDevice(address) {
    var d = deviceFor(address)
    if (!d || d.self) return
    set("devices", devices.map(function(o) {
      return o === d ? Object.assign({}, o, { connected: !d.connected }) : o
    }), ["device", address, d.connected ? "disconnect" : "connect"])
  }

  function setBand(band, value) {
    if (!ready || !buds.customEq) return
    var bands = Object.assign({}, buds.customEq)
    bands[band] = Math.max(-6, Math.min(6, Math.round(value)))
    if (bands[band] === buds.customEq[band]) return
    set("customEq", bands, ["eq-bands", [bands.bass, bands.mid, bands.treble].join(",")])
  }

  function gainText(value) {
    var v = Math.round(value)
    return (v > 0 ? "+" : "") + Commons.I18n.formatNumber(v) + " dB"
  }

  function actionText(gesture) {
    var action = buds.gestures ? buds.gestures[gestureSide + "-" + gesture] : null
    return strings.t("action." + (action || "unknown"))
  }

  function setGesture(action) {
    var all = Object.assign({}, buds.gestures)
    all[gestureSide + "-" + editedGesture] = action
    set("gestures", all, ["gesture", gestureSide, editedGesture, action])
  }

  function ring(side) {
    if (ringing) return
    actionError = ""
    ringProc.command = ["/usr/bin/python3", "-B", backend, "ring", side]
    ringProc.running = true
  }

  // SIGTERM: the backend silences the buds before it leaves.
  function stopRing() { ringProc.running = false }

  function press(section) {
    if (section === "advanced") advancedOpen = !advancedOpen
    else if (section === "gestures") gesturesOpen = !gesturesOpen
    else if (section === "find") findOpen = !(findOpen || ringing)
    else if (section === "stop") stopRing()
    else if (section.indexOf("gesture.") === 0) {
      var name = section.slice(8)
      editedGesture = editedGesture === name ? "" : name
    } else return false
    return true
  }

  function flip(section) {
    if (!ready) return
    if (section === "touchLock") {
      set(section, !buds.touchLock, ["touch", buds.touchLock ? "unlock" : "lock"])
      return
    }
    set(section, !buds[section], [section === "inEar" ? "in-ear" : section, buds[section] ? "off" : "on"])
  }

  // Show the change at once; the refresh after the write shows what stuck.
  function set(key, value, args) {
    var copy = Object.assign({}, buds)
    copy[key] = value
    buds = copy
    rememberLevel()
    run(args)
  }

  function rememberLevel() { if (cancelling) lastLevel = buds.noise }

  // One write at a time; a newer value for the same setting replaces the waiting one.
  function run(args) {
    actionError = ""
    // The buds talk to one process at a time.
    if (ringing) stopRing()
    var setting = args.slice(0, -1).join(" ")
    queue = queue.filter(function(a) { return a.slice(0, -1).join(" ") !== setting }).concat([args])
    next()
  }

  function next() {
    if (actionProc.running || queue.length === 0) return
    var args = queue[0]
    queue = queue.slice(1)
    connecting = args[0] === "connect"
    actionProc.command = ["/usr/bin/python3", "-B", backend].concat(args)
    actionProc.running = true
  }

  function refresh() {
    if (!stateProc.running && !actionProc.running && !ringing) stateProc.running = true
  }

  function readState(text) {
    // An answer from before a change would undo it on screen.
    if (actionProc.running || queue.length > 0) return
    var parsed = null
    try { parsed = JSON.parse(text) } catch (e) {}
    buds = parsed && typeof parsed.status === "string" ? parsed : { status: "error", error: "bad backend output" }
    rememberLevel()
  }

  function statusText() {
    var s = buds.status
    if (s === "loading") return strings.t("status.loading")
    if (s === "disconnected") return strings.t("status.disconnected")
    if (s === "no-device") return strings.t("status.noDevice")
    if (s === "no-bluetooth") return strings.t("status.noBluetooth")
    if (s === "error") return strings.t("status.error").arg(String(buds.error || "").slice(0, 120))
    return ""
  }

  function clampCursor() {
    if (visibleSections.indexOf(focusSection) < 0) focusSection = visibleSections.length ? visibleSections[0] : ""
    selectedIndex = Math.max(0, Math.min(Math.max(0, options(focusSection).length - 1), selectedIndex))
  }

  function moveCursor(dy) {
    if (visibleSections.length === 0) return
    var i = Math.max(0, visibleSections.indexOf(focusSection))
    focusSection = visibleSections[Math.max(0, Math.min(visibleSections.length - 1, i + dy))]
    selectedIndex = Math.max(0, options(focusSection).indexOf(current(focusSection)))
    keyboardMoved = true
  }

  function moveCursorH(dx) {
    if (focusSection.indexOf("band.") === 0 && buds.customEq) {
      var band = focusSection.slice(5)
      setBand(band, buds.customEq[band] + dx)
      return
    }
    var count = options(focusSection).length
    if (count > 0) selectedIndex = (selectedIndex + dx + count) % count
  }

  function activateCursor() {
    if (focusSection === "connect" || focusSection === "disconnect") run([focusSection])
    else if (options(focusSection).length > 0) choose(focusSection, options(focusSection)[selectedIndex])
    else if (focusSection.indexOf("band.") === 0 || press(focusSection)) return
    else if (focusSection !== "") flip(focusSection)
  }

  function hoverCursor(section, index) {
    keyboardMoved = false
    focusSection = section
    selectedIndex = index
  }

  onOpenedChanged: {
    if (!opened) return
    cursorActive = false
    actionError = ""
    advancedOpen = false
    gesturesOpen = false
    editedGesture = ""
    findOpen = false
    refresh()
  }

  // The control channel needs a moment after the audio one connects.
  onConnectedChanged: if (opened) settle.restart()
  Timer { id: settle; interval: 1500; onTriggered: root.refresh() }

  // Touching the buds changes the noise mode, so poll while open.
  Timer {
    interval: 5000
    running: root.opened
    repeat: true
    onTriggered: root.refresh()
  }

  Process {
    id: stateProc
    command: ["/usr/bin/python3", "-B", root.backend, "state"]
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: root.readState(text)
    }
  }

  Process {
    id: actionProc
    stderr: StdioCollector {
      waitForEnd: true
      onStreamFinished: root.actionError = String(text || "").trim().slice(0, 160)
    }
    onRunningChanged: {
      if (running) return
      root.connecting = false
      if (root.queue.length > 0) root.next()
      else root.refresh()
    }
  }

  Process {
    id: ringProc
    stderr: StdioCollector {
      waitForEnd: true
      onStreamFinished: { var e = String(text || "").trim(); if (e !== "") root.actionError = e.slice(0, 160) }
    }
  }

  BarIconButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    dimmed: !root.connected
    // Drawn over the button and not as its iconComponent, which would be
    // scaled off the pixel grid.
    hasVisualContent: true
    active: root.ringing || (root.barBattery >= 0 && root.barBattery <= 15)
    tooltipText: root.barBattery >= 0
      ? strings.t("tooltip").arg(strings.t("title")).arg(Commons.I18n.formatNumber(root.barBattery)) : strings.t("title")
    onPressed: function(b) { root.toggle() }

    DotIcon {
      solid: true
      pitch: Math.max(1, Math.round(Style.bar.iconSize / 12))
      x: Math.round((button.width - width) / 2)
      y: Math.round((button.height - height) / 2)
      scale: button.pressScale
      lit: root.connected
      color: button.active ? button.activeColor : button.foreground
    }
  }

  KeyboardPanel {
    id: panel
    anchorItem: button
    owner: root
    bar: root.bar
    open: root.opened
    focusTarget: panel.loadedContent
    contentWidth: panel.fittedContentWidth(Style.space(400))
    contentHeight: panel.fittedContentHeight(panel.loadedContentHeight, Style.space(900))

    content: PanelKeyCatcher {
      implicitHeight: panelColumn.implicitHeight
      anchors.fill: parent
      onMoveRequested: function(dx, dy) {
        if (!root.cursorActive) { root.cursorActive = true; root.clampCursor(); return }
        if (dy !== 0) root.moveCursor(dy)
        else if (dx !== 0) root.moveCursorH(dx)
      }
      onActivateRequested: if (root.cursorActive) root.activateCursor()
      onCloseRequested: root.close()
      onTabRequested: function(direction) { root.switchPanel(direction) }

      ScrollView {
        id: scrollArea
        anchors.fill: parent
        clip: true
        ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
        ScrollBar.vertical.policy: panelColumn.implicitHeight > height ? ScrollBar.AsNeeded : ScrollBar.AlwaysOff

        Connections {
          target: root
          function onReveal(item) {
            var flick = scrollArea.contentItem
            var top = item.mapToItem(panelColumn, 0, 0).y
            var margin = Style.space(12)
            if (top - margin < flick.contentY) flick.contentY = Math.max(0, top - margin)
            else if (top + item.height + margin > flick.contentY + flick.height)
              flick.contentY = Math.max(0, Math.min(panelColumn.height, top + item.height + margin) - flick.height)
          }
        }

        Column {
          id: panelColumn
          width: scrollArea.availableWidth
          spacing: Style.space(14)

          // ---------- Title ----------
          Item {
            width: parent.width
            implicitHeight: Math.max(heroIcon.implicitHeight, heroLabels.implicitHeight)

            DotIcon {
              id: heroIcon
              pitch: Math.max(3, Math.round(Style.space(3)))
              lit: root.ready
              color: root.bar.foreground
              anchors.left: parent.left
              anchors.verticalCenter: parent.verticalCenter
            }

            Column {
              id: heroLabels
              anchors.left: heroIcon.right
              anchors.leftMargin: Style.space(14)
              anchors.right: parent.right
              anchors.verticalCenter: parent.verticalCenter
              spacing: Style.space(2)

              PlainLabel {
                text: strings.t("title")
                font.pixelSize: Style.font.title
                font.bold: true
                width: parent.width
              }
              PlainLabel {
                text: strings.t("model").toUpperCase()
                color: Qt.darker(root.bar.foreground, 1.4)
                font.pixelSize: Style.font.caption
                font.bold: true
                font.letterSpacing: 1.2
                width: parent.width
              }
            }
          }

          Note {
            visible: !root.ready
            text: root.statusText()
          }
          Note {
            visible: root.actionError !== ""
            text: strings.t("status.actionFailed").arg(root.actionError)
            color: Commons.Color.urgent
          }

          OptionPill {
            visible: root.buds.status === "disconnected"
            section: "connect"
            optionIndex: 0
            width: parent.width
            text: strings.t(root.connecting ? "connecting" : "connect")
            onClicked: if (!root.connecting) root.run(["connect"])
          }

          // ---------- Battery ----------
          Row {
            id: batteryRow
            visible: root.batteries.length > 0
            width: parent.width

            Repeater {
              model: root.batteries

              Column {
                id: cell
                required property var modelData
                width: batteryRow.width / Math.max(1, root.batteries.length)
                spacing: Style.space(6)

                Item {
                  width: Style.space(72)
                  height: width
                  anchors.horizontalCenter: parent.horizontalCenter

                  Canvas {
                    anchors.fill: parent
                    property color fg: root.bar.foreground
                    property color fill: !cell.modelData.charging && cell.modelData.level <= 15
                      ? Commons.Color.urgent : Commons.Color.accent
                    property real level: Math.max(0, Math.min(100, cell.modelData.level)) / 100
                    onFgChanged: requestPaint()
                    onFillChanged: requestPaint()
                    onLevelChanged: requestPaint()
                    onPaint: {
                      var ctx = getContext("2d")
                      ctx.reset()
                      var w = Style.space(7), r = Math.min(width, height) / 2 - w / 2
                      ctx.lineWidth = w
                      ctx.lineCap = "round"
                      ctx.strokeStyle = Qt.rgba(fg.r, fg.g, fg.b, 0.14)
                      ctx.beginPath(); ctx.arc(width / 2, height / 2, r, 0, 2 * Math.PI); ctx.stroke()
                      if (level <= 0) return
                      ctx.strokeStyle = fill
                      ctx.beginPath(); ctx.arc(width / 2, height / 2, r, -Math.PI / 2, -Math.PI / 2 + 2 * Math.PI * level); ctx.stroke()
                    }
                  }

                  PlainLabel {
                    anchors.centerIn: parent
                    text: Commons.I18n.formatNumber(cell.modelData.level) + "%"
                    font.pixelSize: Style.font.body
                    font.bold: true
                  }
                }

                PlainLabel {
                  width: parent.width
                  horizontalAlignment: Text.AlignHCenter
                  text: strings.t(cell.modelData.side) + (cell.modelData.charging ? " · " + strings.t("charging") : "")
                  color: Qt.darker(root.bar.foreground, 1.4)
                  font.pixelSize: Style.font.caption
                }
              }
            }
          }

          Choices { title: strings.t("noise"); section: "mode"; columns: 3 }
          Choices { section: "level"; columns: 4 }
          Choices { title: strings.t("eq"); section: "eq"; columns: 3 }
          Band { band: "bass" }
          Band { band: "mid" }
          Band { band: "treble" }
          Choices { title: strings.t("bass"); section: "bass"; columns: 6 }

          Switch { section: "latency" }
          Switch { section: "touchLock" }

          // ---------- Advanced ----------
          Fold {
            section: "advanced"
            unfolded: root.advancedOpen
            summary: root.buds.codec && root.buds.codec.current ? root.buds.codec.current.toUpperCase() : ""
          }
          Choices { title: strings.t("codec"); section: "codec"; columns: Math.max(1, root.options("codec").length) }
          Note {
            visible: root.visibleSections.indexOf("codec") >= 0
            text: visible ? strings.t("codec." + (root.buds.codec.current || "call")) : ""
          }
          Switch { section: "spatial" }
          Switch { section: "inEar" }
          Switch { section: "dual" }
          Choices { section: "device"; columns: 1 }

          // ---------- Touch controls ----------
          Fold { section: "gestures"; unfolded: root.gesturesOpen }
          Column {
            visible: root.gesturesOpen && root.visibleSections.indexOf("side") >= 0
            width: parent.width
            spacing: Style.space(8)

            Choices { section: "side"; columns: 2 }

            Repeater {
              model: root.gestureNames

              Column {
                id: gestureRow
                required property string modelData
                visible: root.visibleSections.indexOf("gesture." + modelData) >= 0
                width: parent.width
                spacing: Style.space(6)

                OptionPill {
                  id: gesturePill
                  section: "gesture." + gestureRow.modelData
                  optionIndex: 0
                  width: parent.width
                  leftAlign: true
                  horizontalPadding: Style.space(10)
                  text: strings.t(section)
                  onClicked: root.press(section)

                  PlainLabel {
                    anchors.right: parent.right
                    anchors.rightMargin: Style.space(10)
                    anchors.verticalCenter: parent.verticalCenter
                    text: root.actionText(gestureRow.modelData)
                    color: Qt.darker(root.bar.foreground, 1.4)
                    font.pixelSize: Style.font.caption
                  }
                }

                Loader {
                  active: root.editedGesture === gestureRow.modelData
                  visible: active
                  width: parent.width
                  sourceComponent: Choices { section: "action"; columns: 2 }
                }
              }
            }
          }

          // ---------- Find ----------
          Fold { section: "find"; unfolded: root.findOpen || root.ringing }
          Note {
            visible: root.ready && (root.findOpen || root.ringing)
            text: strings.t("find.warning")
          }
          Choices { section: "ring"; columns: 3 }
          OptionPill {
            visible: root.ringing
            section: "stop"
            optionIndex: 0
            width: parent.width
            active: true
            text: strings.t("find.stop")
            onClicked: root.stopRing()
          }

          OptionPill {
            visible: root.ready
            section: "disconnect"
            optionIndex: 0
            width: parent.width
            text: strings.t("disconnect")
            onClicked: root.run(["disconnect"])
          }

          Item { width: parent.width; height: Style.space(4) }
        }
      }
    }
  }

  component PlainLabel: Text {
    textFormat: Text.PlainText
    color: root.bar.foreground
    font.family: root.bar.fontFamily
    elide: Text.ElideRight
  }

  component Note: PlainLabel {
    color: Qt.darker(root.bar.foreground, 1.2)
    font.pixelSize: Style.font.caption
    wrapMode: Text.WordWrap
    elide: Text.ElideNone
    width: parent.width
  }

  component OptionPill: Button {
    id: pill
    required property string section
    required property int optionIndex

    fontSize: Style.font.caption
    foreground: root.bar.foreground
    fontFamily: root.bar.fontFamily
    horizontalPadding: Style.spacing.xs
    verticalPadding: Style.spacing.controlPaddingY
    bordered: true
    hasCursor: root.cursorActive && root.focusSection === section && root.selectedIndex === optionIndex
    onHasCursorChanged: if (hasCursor && root.keyboardMoved) root.reveal(pill)
    onHovered: function(isHovered) { if (isHovered) root.hoverCursor(pill.section, pill.optionIndex) }
  }

  // A heading that opens what is under it.
  component Fold: OptionPill {
    id: fold
    property bool unfolded: false
    property string summary: ""
    visible: root.visibleSections.indexOf(section) >= 0
    optionIndex: 0
    width: parent.width
    bordered: false
    leftAlign: true
    text: (unfolded ? "󰅀  " : (Commons.I18n.rightToLeft ? "󰅁  " : "󰅂  ")) + strings.t(section)
      + (summary !== "" && !unfolded ? "   " + summary : "")
    onClicked: root.press(fold.section)
  }

  // One setting as a grid of pills, with its title above.
  component Choices: Column {
    id: choices
    required property string section
    property string title: ""
    property int columns: 3

    visible: root.visibleSections.indexOf(section) >= 0
    width: parent.width
    spacing: Style.space(10)

    PanelSectionHeader {
      visible: choices.title !== ""
      text: choices.title
      foreground: root.bar.foreground
      fontFamily: root.bar.fontFamily
    }

    Grid {
      id: grid
      width: parent.width
      columns: choices.columns
      spacing: Style.spacing.xs

      Repeater {
        model: root.options(choices.section)

        OptionPill {
          required property string modelData
          required property int index
          section: choices.section
          optionIndex: index
          width: (grid.width - grid.spacing * (grid.columns - 1)) / grid.columns
          text: root.optionText(choices.section, modelData)
          active: choices.section === "device"
            ? root.deviceFor(modelData) !== null && root.deviceFor(modelData).connected
            : root.current(choices.section) === modelData
          onClicked: root.choose(choices.section, modelData)
        }
      }
    }
  }

  // One band of the custom equalizer; right click puts it back to 0.
  component Band: CursorSurface {
    id: bandRow
    required property string band
    readonly property string section: "band." + band
    visible: root.visibleSections.indexOf(section) >= 0
    width: parent.width
    height: slider.implicitHeight + Style.spacing.controlGap
    hasCursor: root.cursorActive && root.focusSection === section
    onHasCursorChanged: if (hasCursor && root.keyboardMoved) root.reveal(bandRow)
    foreground: root.bar.foreground
    outline: true

    PlainLabel {
      id: bandName
      anchors.left: parent.left
      anchors.leftMargin: Style.space(10)
      anchors.verticalCenter: parent.verticalCenter
      width: Style.space(64)
      text: strings.t(bandRow.section)
      font.pixelSize: Style.font.caption
    }
    PanelSlider {
      id: slider
      bar: root.bar
      anchors.left: bandName.right
      anchors.right: bandGain.left
      anchors.verticalCenter: parent.verticalCenter
      minimum: -6
      maximum: 6
      step: 1
      integer: true
      value: root.ready && root.buds.customEq ? root.buds.customEq[bandRow.band] : 0
      onReleased: function(v) { root.setBand(bandRow.band, v) }
      onRightClicked: root.setBand(bandRow.band, 0)
    }
    PlainLabel {
      id: bandGain
      anchors.right: parent.right
      anchors.rightMargin: Style.space(10)
      anchors.verticalCenter: parent.verticalCenter
      width: Style.space(52)
      horizontalAlignment: Text.AlignRight
      text: root.gainText(slider.dragging ? slider.liveValue : slider.value)
      color: Qt.darker(root.bar.foreground, 1.4)
      font.pixelSize: Style.font.caption
      font.bold: true
    }
    HoverHandler { onHoveredChanged: if (hovered) root.hoverCursor(bandRow.section, 0) }
  }

  component Switch: Toggle {
    id: toggle
    required property string section
    visible: root.visibleSections.indexOf(section) >= 0
    width: parent.width
    label: strings.t(section)
    description: strings.t(section + ".hint")
    checked: root.ready && root.buds[section] === true
    hasCursor: root.cursorActive && root.focusSection === section
    foreground: root.bar.foreground
    fontFamily: root.bar.fontFamily
    onClicked: root.flip(toggle.section)
    onHovered: function(isHovered) { if (isHovered) root.hoverCursor(toggle.section, 0) }
  }
}
