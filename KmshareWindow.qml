import QtQuick
import QtQuick.Controls
import Quickshell
import Quickshell.Io
import qs.Commons

// Boxy neobrutalist KMShare control window (replaces the external lan-mouse
// GTK4 window with a KMShare-branded UI by Dharaneesh20).
FloatingWindow {
  id: win

  property string pluginDir: ""
  property int configuredPort: 4242
  property string statusBanner: ""
  property bool statusIsError: false

  property var stateData: ({
    hostname: "localhost",
    port: 4242,
    fingerprint: "",
    localMac: "",
    localIps: [],
    pairingKey: "",
    configPath: "",
    daemonRunning: false,
    clients: [],
    authorized: [],
    peers: [],
    network: ({})
  })

  property bool showAddClient: false
  property bool showAuthorize: false
  property bool showPairKey: false
  property string newPosition: "left"
  property string newClientMac: ""
  property string pairPosition: "left"
  property var scanResults: []
  property bool scanning: false

  // Dark neobrutalist palette: sharp 0px corners, 2px borders, hard 4px shadows.
  readonly property color bgCanvas: "#121216"
  readonly property color bgCard: "#1C1C22"
  readonly property color bgInset: "#15151A"
  readonly property color inkBorder: "#EAE6DF"
  readonly property color shadowHard: "#000000"
  readonly property color textPrimary: "#F5F2EB"
  readonly property color textMuted: "#A6A29A"
  readonly property color accentYellow: "#FFE156"
  readonly property color accentMint: "#4ADE80"
  readonly property color accentCyan: "#38BDF8"
  readonly property color accentCoral: "#FF6B6B"
  readonly property string uiFont: Style.font.family

  title: "KMShare — by Dharaneesh20"
  color: bgCanvas
  implicitWidth: 680
  implicitHeight: 720
  minimumSize: Qt.size(340, 360)
  visible: false

  function open() {
    win.statusBanner = ""
    win.statusIsError = false
    refresh()
    win.visible = true
  }

  function close() {
    if (scanProc.running) {
      scanProc.running = false
    }
    win.scanning = false
    win.visible = false
  }

  function scriptPath(name) {
    return win.pluginDir + "/scripts/" + name
  }

  function refresh() {
    if (!win.pluginDir || stateProc.running) return
    stateProc.lastExitCode = 0
    stateProc.command = [scriptPath("gui-state"), "--port", String(win.configuredPort)]
    stateProc.running = true
  }

  function runAction(args) {
    if (!win.pluginDir || actionProc.running) return
    actionProc.lastExitCode = 0
    actionProc.command = [scriptPath("gui-action")].concat(args)
    actionProc.running = true
  }

  function scanLan() {
    if (!win.pluginDir || scanProc.running) return
    win.scanning = true
    scanProc.lastExitCode = 0
    scanProc.command = [scriptPath("gui-action"), "scan-lan", String(win.stateData.port || win.configuredPort)]
    scanProc.running = true
  }

  function copyText(text, label) {
    if (!text) return
    Util.execArgv(["bash", "-c", 'printf %s "$1" | wl-copy', "copy", String(text)])
    win.statusIsError = false
    win.statusBanner = "Copied " + label + " to clipboard"
    bannerTimer.restart()
  }

  Timer {
    id: bannerTimer
    interval: 4000
    onTriggered: win.statusBanner = ""
  }

  Process {
    id: stateProc
    running: false
    command: []
    property int lastExitCode: 0
    stdout: StdioCollector {
      id: stateOut
      waitForEnd: true
      onStreamFinished: {
        if (stateProc.lastExitCode !== 0) return
        try {
          var parsed = JSON.parse(String(text || "{}"))
          if (parsed && typeof parsed === "object") win.stateData = parsed
        } catch (e) {}
      }
    }
    stderr: StdioCollector { id: stateErr; waitForEnd: true }
    onExited: function(exitCode) {
      lastExitCode = exitCode
      if (exitCode !== 0) return
      if (String(stateOut.text || "").trim() !== "") {
        try {
          var parsed = JSON.parse(String(stateOut.text))
          if (parsed && typeof parsed === "object") win.stateData = parsed
        } catch (e) {}
      }
    }
  }

  Process {
    id: actionProc
    running: false
    command: []
    property int lastExitCode: 0
    stdout: StdioCollector {
      id: actOut
      waitForEnd: true
      onStreamFinished: {
        if (actionProc.lastExitCode === 0) {
          win.statusIsError = false
          win.statusBanner = String(text || "").trim() || "Done"
          win.showAddClient = false
          win.showAuthorize = false
          bannerTimer.restart()
        }
      }
    }
    stderr: StdioCollector {
      id: actErr
      waitForEnd: true
      onStreamFinished: {
        if (actionProc.lastExitCode !== 0) {
          var err = String(text || "").trim()
          if (err !== "") {
            win.statusIsError = true
            win.statusBanner = err
            bannerTimer.restart()
          }
        }
      }
    }
    onExited: function(exitCode) {
      lastExitCode = exitCode
      var out = String(actOut.text || "").trim()
      var err = String(actErr.text || "").trim()
      if (exitCode === 0) {
        win.statusIsError = false
        win.statusBanner = out || "Done"
        win.showAddClient = false
        win.showAuthorize = false
        win.showPairKey = false
        win.newClientMac = ""
      } else {
        win.statusIsError = true
        win.statusBanner = err || "Action failed"
      }
      bannerTimer.restart()
      win.refresh()
    }
  }

  Process {
    id: scanProc
    running: false
    command: []
    property int lastExitCode: 0
    stdout: StdioCollector { id: scanOut; waitForEnd: true }
    stderr: StdioCollector { id: scanErr; waitForEnd: true }
    onExited: function(exitCode) {
      lastExitCode = exitCode
      win.scanning = false
      if (exitCode !== 0) {
        win.statusIsError = true
        win.statusBanner = String(scanErr.text || "").trim() || "LAN scan failed"
        bannerTimer.restart()
        return
      }
      try {
        var parsed = JSON.parse(String(scanOut.text || "{}"))
        win.scanResults = parsed.discovered || []
        var synced = parsed.syncedPeers || []
        var truncNote = parsed.truncated ? " (truncated)" : ""
        if (synced.length > 0) {
          win.statusIsError = false
          win.statusBanner = "Updated IP by fingerprint/MAC for " + synced.length + " peer(s)" + truncNote
          bannerTimer.restart()
          win.refresh()
        } else {
          win.statusIsError = false
          win.statusBanner = "Found " + win.scanResults.length + " host(s) on LAN" + truncNote
          bannerTimer.restart()
        }
      } catch (e) {
        win.statusIsError = true
        win.statusBanner = "Could not parse LAN scan output"
        bannerTimer.restart()
      }
    }
  }

  // ---- Reusable Neobrutalist Components ---------------------------------

  component NeoCard: Item {
    id: card
    property color fill: win.bgCard
    property color shadowColor: win.shadowHard
    property int borderWidth: 2
    property int shadowOffset: 4
    default property alias innerChildren: body.data

    implicitHeight: body.implicitHeight + 28 + shadowOffset

    Rectangle {
      x: card.shadowOffset
      y: card.shadowOffset
      width: parent.width - card.shadowOffset
      height: parent.height - card.shadowOffset
      color: card.shadowColor
    }

    Rectangle {
      width: parent.width - card.shadowOffset
      height: parent.height - card.shadowOffset
      color: card.fill
      border.width: card.borderWidth
      border.color: win.inkBorder

      Column {
        id: body
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.margins: 14
        spacing: 10
      }
    }
  }

  component NeoButton: Item {
    id: btn
    property string text: ""
    property color fill: win.accentYellow
    property color textColor: "#121216"
    property bool disabled: false
    signal clicked()

    implicitWidth: Math.max(76, lbl.implicitWidth + 24)
    implicitHeight: 34

    readonly property bool pressed: mouseArea.pressed && !disabled

    Rectangle {
      x: 3
      y: 3
      width: parent.width - 3
      height: parent.height - 3
      color: win.shadowHard
      visible: !btn.disabled
    }

    Rectangle {
      x: btn.pressed ? 2 : 0
      y: btn.pressed ? 2 : 0
      width: parent.width - 3
      height: parent.height - 3
      color: btn.disabled ? "#2A2A32" : (mouseArea.containsMouse ? Qt.lighter(btn.fill, 1.08) : btn.fill)
      border.width: 2
      border.color: btn.disabled ? "#555560" : win.inkBorder

      Text {
        id: lbl
        anchors.centerIn: parent
        textFormat: Text.PlainText
        text: btn.text
        color: btn.disabled ? win.textMuted : btn.textColor
        font.family: win.uiFont
        font.pixelSize: 13
        font.bold: true
      }
    }

    MouseArea {
      id: mouseArea
      anchors.fill: parent
      hoverEnabled: true
      enabled: !btn.disabled
      cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
      onClicked: btn.clicked()
    }
  }

  component NeoInput: Rectangle {
    id: inp
    property alias text: field.text
    property alias placeholderText: field.placeholderText
    implicitHeight: 36
    color: win.bgInset
    border.width: 2
    border.color: field.activeFocus ? win.accentYellow : win.inkBorder

    TextField {
      id: field
      anchors.fill: parent
      anchors.margins: 4
      color: win.textPrimary
      placeholderTextColor: win.textMuted
      font.family: win.uiFont
      font.pixelSize: 13
      background: Item {}
    }
  }

  // ---- Main Layout ------------------------------------------------------

  Flickable {
    id: flick
    anchors.fill: parent
    anchors.margins: 14
    contentWidth: width
    contentHeight: mainCol.implicitHeight + 16
    clip: true
    boundsBehavior: Flickable.StopAtBounds
    ScrollBar.vertical: ScrollBar { id: vbar; policy: ScrollBar.AsNeeded }

    Column {
      id: mainCol
      width: Math.max(200, flick.width - (vbar.visible ? vbar.width + 6 : 0))
      spacing: 14

      // ---- Top Bar -----------------------------------------------------
      Flow {
        width: parent.width
        spacing: 10

        Row {
          spacing: 10
          width: Math.min(parent.width, Math.max(240, parent.width - controlsRow.implicitWidth - 12))

          Rectangle {
            width: 38
            height: 38
            color: win.accentYellow
            border.width: 2
            border.color: win.inkBorder

            Text {
              anchors.centerIn: parent
              textFormat: Text.PlainText
              text: "󰍽"
              color: "#121216"
              font.family: win.uiFont
              font.pixelSize: 20
            }
          }

          Column {
            width: parent.width - 48
            anchors.verticalCenter: parent.verticalCenter
            spacing: 2

            Flow {
              width: parent.width
              spacing: 8
              Text {
                textFormat: Text.PlainText
                text: "KMShare"
                color: win.textPrimary
                font.family: win.uiFont
                font.pixelSize: 20
                font.bold: true
              }
              Rectangle {
                width: authorTxt.implicitWidth + 14
                height: 22
                color: win.accentCyan
                border.width: 2
                border.color: win.inkBorder
                Text {
                  id: authorTxt
                  anchors.centerIn: parent
                  textFormat: Text.PlainText
                  text: "by Dharaneesh20"
                  color: "#121216"
                  font.family: win.uiFont
                  font.pixelSize: 11
                  font.bold: true
                }
              }
            }

            Text {
              width: parent.width
              textFormat: Text.PlainText
              text: "Share your mouse & keyboard across computers on your LAN"
              color: win.textMuted
              font.family: win.uiFont
              font.pixelSize: 12
              wrapMode: Text.WordWrap
            }
          }
        }

        Row {
          id: controlsRow
          spacing: 8

          Rectangle {
            anchors.verticalCenter: parent.verticalCenter
            width: statusPill.implicitWidth + 16
            height: 34
            color: win.stateData.daemonRunning ? win.accentMint : win.accentCoral
            border.width: 2
            border.color: win.inkBorder
            Text {
              id: statusPill
              anchors.centerIn: parent
              textFormat: Text.PlainText
              text: win.stateData.daemonRunning ? "RUNNING" : "STOPPED"
              color: "#121216"
              font.family: win.uiFont
              font.pixelSize: 11
              font.bold: true
            }
          }

          NeoButton {
            anchors.verticalCenter: parent.verticalCenter
            text: "Refresh"
            fill: win.bgCard
            textColor: win.textPrimary
            onClicked: win.refresh()
          }

          NeoButton {
            anchors.verticalCenter: parent.verticalCenter
            text: "Close"
            fill: win.accentCoral
            onClicked: win.close()
          }
        }
      }

      // ---- Feedback Banner ----------------------------------------------
      Rectangle {
        visible: win.statusBanner !== ""
        width: parent.width
        height: bannerLbl.implicitHeight + 16
        color: win.statusIsError ? win.accentCoral : win.accentMint
        border.width: 2
        border.color: win.inkBorder

        Text {
          id: bannerLbl
          anchors.fill: parent
          anchors.margins: 8
          textFormat: Text.PlainText
          text: win.statusBanner
          color: "#121216"
          font.family: win.uiFont
          font.pixelSize: 12
          font.bold: true
          wrapMode: Text.WordWrap
        }
      }

      // ---- General Section ----------------------------------------------
      Text {
        textFormat: Text.PlainText
        text: "GENERAL"
        color: win.accentYellow
        font.family: win.uiFont
        font.pixelSize: 12
        font.bold: true
        font.letterSpacing: 1.5
      }

      NeoCard {
        width: parent.width

        Row {
          width: parent.width
          spacing: 10

          Column {
            width: parent.width - hostCopyBtn.width - portBox.width - 20
            anchors.verticalCenter: parent.verticalCenter
            spacing: 2
            Text {
              textFormat: Text.PlainText
              text: "Hostname & Port"
              color: win.textPrimary
              font.family: win.uiFont
              font.pixelSize: 13
              font.bold: true
            }
            Text {
              textFormat: Text.PlainText
              text: String(win.stateData.hostname || "localhost")
              color: win.accentCyan
              font.family: "monospace"
              font.pixelSize: 13
              font.bold: true
              elide: Text.ElideRight
              width: parent.width
            }
          }

          NeoButton {
            id: hostCopyBtn
            anchors.verticalCenter: parent.verticalCenter
            text: "Copy"
            fill: win.accentYellow
            onClicked: win.copyText(win.stateData.hostname, "hostname")
          }

          Rectangle {
            id: portBox
            anchors.verticalCenter: parent.verticalCenter
            width: 72
            height: 34
            color: win.bgInset
            border.width: 2
            border.color: win.inkBorder
            Text {
              anchors.centerIn: parent
              textFormat: Text.PlainText
              text: String(win.stateData.port || 4242)
              color: win.textPrimary
              font.family: "monospace"
              font.pixelSize: 13
              font.bold: true
            }
          }
        }

        Rectangle { width: parent.width; height: 2; color: "#2D2D36" }

        Row {
          width: parent.width
          spacing: 10

          Column {
            width: parent.width - fpCopyBtn.width - 10
            anchors.verticalCenter: parent.verticalCenter
            spacing: 4
            Text {
              textFormat: Text.PlainText
              text: "Certificate Fingerprint (SHA-256)"
              color: win.textPrimary
              font.family: win.uiFont
              font.pixelSize: 13
              font.bold: true
            }
            Text {
              width: parent.width
              textFormat: Text.PlainText
              text: win.stateData.fingerprint
                ? String(win.stateData.fingerprint)
                : "Not generated yet — start the daemon once to generate a certificate"
              color: win.stateData.fingerprint ? win.textMuted : win.accentCoral
              font.family: win.stateData.fingerprint ? "monospace" : win.uiFont
              font.pixelSize: 11
              wrapMode: Text.WrapAnywhere
            }
          }

          NeoButton {
            id: fpCopyBtn
            anchors.verticalCenter: parent.verticalCenter
            text: "Copy"
            fill: win.accentYellow
            disabled: !win.stateData.fingerprint
            onClicked: win.copyText(win.stateData.fingerprint, "fingerprint")
          }
        }

        Rectangle { width: parent.width; height: 2; color: "#2D2D36" }

        Row {
          width: parent.width
          spacing: 10

          Column {
            width: parent.width - pairCopyBtn.width - 10
            anchors.verticalCenter: parent.verticalCenter
            spacing: 4
            Text {
              textFormat: Text.PlainText
              text: "MAC ID & One-Time Pairing Key"
              color: win.textPrimary
              font.family: win.uiFont
              font.pixelSize: 13
              font.bold: true
            }
            Text {
              width: parent.width
              textFormat: Text.PlainText
              text: "MAC: " + (win.stateData.localMac || "unknown") +
                    (win.stateData.localIps && win.stateData.localIps.length > 0
                      ? "  |  IP: " + win.stateData.localIps.join(", ")
                      : "")
              color: win.accentCyan
              font.family: "monospace"
              font.pixelSize: 11
              wrapMode: Text.WrapAnywhere
            }
            Text {
              width: parent.width
              textFormat: Text.PlainText
              text: win.stateData.pairingKey
                ? String(win.stateData.pairingKey)
                : "Pairing key unavailable (ensure openssl is installed)"
              color: win.stateData.pairingKey ? win.textMuted : win.accentCoral
              font.family: "monospace"
              font.pixelSize: 10
              elide: Text.ElideMiddle
            }
          }

          NeoButton {
            id: pairCopyBtn
            anchors.verticalCenter: parent.verticalCenter
            text: win.stateData.pairingKey ? "Copy Key" : "Generate Key"
            fill: win.stateData.pairingKey ? win.accentMint : win.accentYellow
            onClicked: {
              if (win.stateData.pairingKey) {
                win.copyText(win.stateData.pairingKey, "pairing key")
              } else {
                win.runAction(["generate-key"])
              }
            }
          }
        }
      }

      // ---- LAN Scanner & Key-Pair Pairing -------------------------------
      Item {
        width: parent.width
        implicitHeight: Math.max(scanHdr.implicitHeight, scanBtnRow.implicitHeight)

        Text {
          id: scanHdr
          anchors.left: parent.left
          anchors.verticalCenter: parent.verticalCenter
          textFormat: Text.PlainText
          text: "LAN DISCOVERY & PAIRING"
          color: win.accentYellow
          font.family: win.uiFont
          font.pixelSize: 12
          font.bold: true
          font.letterSpacing: 1.5
        }

        Row {
          id: scanBtnRow
          anchors.right: parent.right
          anchors.verticalCenter: parent.verticalCenter
          spacing: 8

          NeoButton {
            text: win.scanning ? "Scanning..." : "Scan LAN"
            fill: win.accentCyan
            disabled: win.scanning
            onClicked: win.scanLan()
          }

          NeoButton {
            text: win.showPairKey ? "Cancel" : "Pair with Key"
            fill: win.showPairKey ? win.bgCard : win.accentMint
            textColor: win.showPairKey ? win.textPrimary : "#121216"
            onClicked: win.showPairKey = !win.showPairKey
          }
        }
      }

      NeoCard {
        visible: win.showPairKey
        width: parent.width
        fill: "#22222A"
        shadowColor: win.accentMint

        Text {
          textFormat: Text.PlainText
          text: "First-Time Pairing (Paste Key from Other System)"
          color: win.textPrimary
          font.family: win.uiFont
          font.pixelSize: 14
          font.bold: true
        }

        NeoInput {
          id: pairKeyInput
          width: parent.width
          placeholderText: "Paste kmshare1:... pairing key here"
        }

        Flow {
          width: parent.width
          spacing: 8

          Repeater {
            model: ["left", "right", "top", "bottom"]
            delegate: NeoButton {
              required property string modelData
              text: modelData.toUpperCase()
              fill: win.pairPosition === modelData ? win.accentCyan : win.bgInset
              textColor: win.pairPosition === modelData ? "#121216" : win.textPrimary
              onClicked: win.pairPosition = modelData
            }
          }

          NeoButton {
            text: "Pair Host"
            fill: win.accentMint
            onClicked: win.runAction([
              "pair-key",
              pairKeyInput.text.trim(),
              win.pairPosition
            ])
          }
        }
      }

      Repeater {
        model: win.scanResults || []
        delegate: NeoCard {
          required property var modelData
          width: mainCol.width

          Row {
            width: parent.width
            spacing: 10

            Column {
              width: parent.width - useDiscoveredBtn.width - 10
              anchors.verticalCenter: parent.verticalCenter
              spacing: 2
              Text {
                textFormat: Text.PlainText
                text: String(modelData.ip || "") + (modelData.hostname ? " (" + modelData.hostname + ")" : "")
                color: win.textPrimary
                font.family: "monospace"
                font.pixelSize: 13
                font.bold: true
                elide: Text.ElideRight
                width: parent.width
              }
              Text {
                textFormat: Text.PlainText
                text: "MAC: " + String(modelData.mac || "") +
                      "  |  " + String(modelData.interface || "") +
                      "  |  " + String(modelData.discoverySource || "neighbor").toUpperCase() +
                      (modelData.ipChanged ? (modelData.syncSkippedReason ? "  |  UNVERIFIED FP" : "  |  IP UPDATED") : (modelData.isKnownPeer ? "  |  PAIRED" : ""))
                color: modelData.isKmsharePeer ? win.accentMint : win.textMuted
                font.family: "monospace"
                font.pixelSize: 11
                elide: Text.ElideRight
                width: parent.width
              }
            }

            NeoButton {
              id: useDiscoveredBtn
              anchors.verticalCenter: parent.verticalCenter
              text: modelData.isKnownPeer ? "Paired" : "Use"
              fill: modelData.isKnownPeer ? win.bgInset : win.accentYellow
              textColor: modelData.isKnownPeer ? win.textMuted : "#121216"
              disabled: modelData.isKnownPeer === true
              onClicked: {
                addHostInput.text = String(modelData.hostname || modelData.ip || "")
                addIpsInput.text = String(modelData.ip || "")
                win.newClientMac = String(modelData.mac || "")
                win.showAddClient = true
              }
            }
          }
        }
      }

      // ---- Connections Section ------------------------------------------
      Item {
        width: parent.width
        implicitHeight: Math.max(connHdr.implicitHeight, addClientBtn.implicitHeight)

        Text {
          id: connHdr
          anchors.left: parent.left
          anchors.verticalCenter: parent.verticalCenter
          textFormat: Text.PlainText
          text: "CONNECTIONS"
          color: win.accentYellow
          font.family: win.uiFont
          font.pixelSize: 12
          font.bold: true
          font.letterSpacing: 1.5
        }

        NeoButton {
          id: addClientBtn
          anchors.right: parent.right
          anchors.verticalCenter: parent.verticalCenter
          text: win.showAddClient ? "Cancel" : "+ Add"
          fill: win.showAddClient ? win.bgCard : win.accentYellow
          textColor: win.showAddClient ? win.textPrimary : "#121216"
          onClicked: win.showAddClient = !win.showAddClient
        }
      }

      NeoCard {
        visible: win.showAddClient
        width: parent.width
        fill: "#22222A"
        shadowColor: win.accentYellow

        Text {
          textFormat: Text.PlainText
          text: "Add Client Computer"
          color: win.textPrimary
          font.family: win.uiFont
          font.pixelSize: 14
          font.bold: true
        }

        Row {
          width: parent.width
          spacing: 8
          NeoInput {
            id: addHostInput
            width: parent.width - 110
            placeholderText: "Hostname (e.g. desktop.local)"
          }
          NeoInput {
            id: addPortInput
            width: 102
            text: "4242"
            placeholderText: "Port"
          }
        }

        NeoInput {
          id: addIpsInput
          width: parent.width
          placeholderText: "Optional IPs (comma-separated, e.g. 192.168.100.25)"
        }

        Flow {
          width: parent.width
          spacing: 8

          Repeater {
            model: ["left", "right", "top", "bottom"]
            delegate: NeoButton {
              required property string modelData
              text: modelData.toUpperCase()
              fill: win.newPosition === modelData ? win.accentCyan : win.bgInset
              textColor: win.newPosition === modelData ? "#121216" : win.textPrimary
              onClicked: win.newPosition = modelData
            }
          }

          NeoButton {
            text: "Save Client"
            fill: win.accentMint
            onClicked: win.runAction([
              "add-client",
              addHostInput.text.trim(),
              addPortInput.text.trim() || "4242",
              win.newPosition,
              addIpsInput.text.trim(),
              win.newClientMac
            ])
          }
        }
      }

      NeoCard {
        width: parent.width
        visible: !win.stateData.clients || win.stateData.clients.length === 0

        Text {
          textFormat: Text.PlainText
          text: "No connections!"
          color: win.textPrimary
          font.family: win.uiFont
          font.pixelSize: 13
          font.bold: true
        }
        Text {
          textFormat: Text.PlainText
          text: "Add a client computer via the + Add button above."
          color: win.textMuted
          font.family: win.uiFont
          font.pixelSize: 12
        }
      }

      Repeater {
        model: win.stateData.clients || []
        delegate: NeoCard {
          required property var modelData
          width: mainCol.width

          Flow {
            width: parent.width
            spacing: 10

            Column {
              width: Math.min(parent.width, Math.max(160, parent.width - clientActionsRow.implicitWidth - 12))
              spacing: 2
              Text {
                textFormat: Text.PlainText
                text: String(modelData.hostname || "unnamed") + ":" + String(modelData.port || 4242)
                color: win.textPrimary
                font.family: "monospace"
                font.pixelSize: 13
                font.bold: true
                elide: Text.ElideRight
                width: parent.width
              }
              Text {
                textFormat: Text.PlainText
                visible: modelData.ips && modelData.ips.length > 0
                text: modelData.ips ? modelData.ips.join(", ") : ""
                color: win.textMuted
                font.family: "monospace"
                font.pixelSize: 11
                wrapMode: Text.WordWrap
                width: parent.width
              }
            }

            Row {
              id: clientActionsRow
              spacing: 8

              Rectangle {
                id: posTag
                anchors.verticalCenter: parent.verticalCenter
                width: 68
                height: 34
                color: win.accentCyan
                border.width: 2
                border.color: win.inkBorder
                Text {
                  anchors.centerIn: parent
                  textFormat: Text.PlainText
                  text: String(modelData.position || "left").toUpperCase()
                  color: "#121216"
                  font.family: win.uiFont
                  font.pixelSize: 11
                  font.bold: true
                }
              }

              NeoButton {
                id: toggleBtn
                anchors.verticalCenter: parent.verticalCenter
                text: modelData.active ? "Active" : "Paused"
                fill: modelData.active ? win.accentMint : win.bgInset
                textColor: modelData.active ? "#121216" : win.textPrimary
                disabled: !win.stateData.daemonRunning
                onClicked: win.runAction([
                  "toggle-client",
                  String(modelData.id),
                  modelData.active ? "false" : "true"
                ])
              }

              NeoButton {
                id: removeClientBtn
                anchors.verticalCenter: parent.verticalCenter
                text: "Remove"
                fill: win.accentCoral
                onClicked: win.runAction([
                  "remove-client",
                  String(modelData.id),
                  String(modelData.hostname || "")
                ])
              }
            }
          }
        }
      }

      // ---- Incoming Connections Section ---------------------------------
      Item {
        width: parent.width
        implicitHeight: Math.max(incHdr.implicitHeight, authBtn.implicitHeight)

        Text {
          id: incHdr
          anchors.left: parent.left
          anchors.verticalCenter: parent.verticalCenter
          textFormat: Text.PlainText
          text: "INCOMING CONNECTIONS"
          color: win.accentYellow
          font.family: win.uiFont
          font.pixelSize: 12
          font.bold: true
          font.letterSpacing: 1.5
        }

        NeoButton {
          id: authBtn
          anchors.right: parent.right
          anchors.verticalCenter: parent.verticalCenter
          text: win.showAuthorize ? "Cancel" : "Authorize"
          fill: win.showAuthorize ? win.bgCard : win.accentYellow
          textColor: win.showAuthorize ? win.textPrimary : "#121216"
          onClicked: win.showAuthorize = !win.showAuthorize
        }
      }

      NeoCard {
        visible: win.showAuthorize
        width: parent.width
        fill: "#22222A"
        shadowColor: win.accentYellow

        Text {
          textFormat: Text.PlainText
          text: "Authorize Remote Fingerprint"
          color: win.textPrimary
          font.family: win.uiFont
          font.pixelSize: 14
          font.bold: true
        }

        NeoInput {
          id: authDescInput
          width: parent.width
          placeholderText: "Device name (e.g. Work Laptop)"
        }

        NeoInput {
          id: authFpInput
          width: parent.width
          placeholderText: "SHA-256 fingerprint (aa:bb:cc:...)"
        }

        Item {
          width: parent.width
          implicitHeight: authSaveBtn.implicitHeight
          NeoButton {
            id: authSaveBtn
            anchors.right: parent.right
            text: "Authorize Key"
            fill: win.accentMint
            onClicked: win.runAction([
              "authorize-key",
              authDescInput.text.trim(),
              authFpInput.text.trim()
            ])
          }
        }
      }

      NeoCard {
        width: parent.width
        visible: !win.stateData.authorized || win.stateData.authorized.length === 0

        Text {
          textFormat: Text.PlainText
          text: "No devices registered!"
          color: win.textPrimary
          font.family: win.uiFont
          font.pixelSize: 13
          font.bold: true
        }
        Text {
          textFormat: Text.PlainText
          text: "Authorize a remote device via the Authorize button above."
          color: win.textMuted
          font.family: win.uiFont
          font.pixelSize: 12
        }
      }

      Repeater {
        model: win.stateData.authorized || []
        delegate: NeoCard {
          required property var modelData
          width: mainCol.width

          Row {
            width: parent.width
            spacing: 10

            Column {
              width: parent.width - revokeBtn.width - 10
              anchors.verticalCenter: parent.verticalCenter
              spacing: 2
              Text {
                textFormat: Text.PlainText
                text: String(modelData.description || "Authorized device")
                color: win.textPrimary
                font.family: win.uiFont
                font.pixelSize: 13
                font.bold: true
              }
              Text {
                width: parent.width
                textFormat: Text.PlainText
                text: String(modelData.fingerprint || "")
                color: win.textMuted
                font.family: "monospace"
                font.pixelSize: 11
                wrapMode: Text.WrapAnywhere
              }
            }

            NeoButton {
              id: revokeBtn
              anchors.verticalCenter: parent.verticalCenter
              text: "Revoke"
              fill: win.accentCoral
              onClicked: win.runAction([
                "remove-authorized-key",
                String(modelData.fingerprint || "")
              ])
            }
          }
        }
      }
    }
  }
}
