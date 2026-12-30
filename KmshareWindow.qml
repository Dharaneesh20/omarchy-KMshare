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
    configPath: "",
    daemonRunning: false,
    clients: [],
    authorized: []
  })

  property bool showAddClient: false
  property bool showAuthorize: false
  property string newPosition: "left"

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
  implicitWidth: 700
  implicitHeight: 740
  minimumSize: Qt.size(540, 520)
  visible: false

  function open() {
    win.statusBanner = ""
    win.statusIsError = false
    refresh()
    win.visible = true
  }

  function close() {
    win.visible = false
  }

  function scriptPath(name) {
    return win.pluginDir + "/scripts/" + name
  }

  function refresh() {
    if (!win.pluginDir || stateProc.running) return
    stateProc.command = [scriptPath("gui-state"), "--port", String(win.configuredPort)]
    stateProc.running = true
  }

  function runAction(args) {
    if (!win.pluginDir || actionProc.running) return
    actionProc.command = [scriptPath("gui-action")].concat(args)
    actionProc.running = true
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
    stdout: StdioCollector { id: stateOut; waitForEnd: true }
    stderr: StdioCollector { id: stateErr; waitForEnd: true }
    onExited: function(exitCode) {
      if (exitCode !== 0) return
      try {
        var parsed = JSON.parse(String(stateOut.text || "{}"))
        if (parsed && typeof parsed === "object") win.stateData = parsed
      } catch (e) {}
    }
  }

  Process {
    id: actionProc
    running: false
    command: []
    stdout: StdioCollector { id: actOut; waitForEnd: true }
    stderr: StdioCollector { id: actErr; waitForEnd: true }
    onExited: function(exitCode) {
      var out = String(actOut.text || "").trim()
      var err = String(actErr.text || "").trim()
      if (exitCode === 0) {
        win.statusIsError = false
        win.statusBanner = out || "Done"
        win.showAddClient = false
        win.showAuthorize = false
      } else {
        win.statusIsError = true
        win.statusBanner = err || "Action failed"
      }
      bannerTimer.restart()
      win.refresh()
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
    anchors.margins: 20
    contentWidth: width
    contentHeight: mainCol.implicitHeight + 20
    clip: true
    boundsBehavior: Flickable.StopAtBounds
    ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

    Column {
      id: mainCol
      width: flick.width
      spacing: 16

      // ---- Top Bar -----------------------------------------------------
      Row {
        width: parent.width
        spacing: 10

        Rectangle {
          width: 40
          height: 40
          color: win.accentYellow
          border.width: 2
          border.color: win.inkBorder

          Text {
            anchors.centerIn: parent
            textFormat: Text.PlainText
            text: "󰍽"
            color: "#121216"
            font.family: win.uiFont
            font.pixelSize: 22
          }
        }

        Column {
          anchors.verticalCenter: parent.verticalCenter
          spacing: 2

          Row {
            spacing: 8
            Text {
              textFormat: Text.PlainText
              text: "KMShare"
              color: win.textPrimary
              font.family: win.uiFont
              font.pixelSize: 22
              font.bold: true
            }
            Rectangle {
              anchors.verticalCenter: parent.verticalCenter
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
            textFormat: Text.PlainText
            text: "Share your mouse & keyboard across computers on your LAN"
            color: win.textMuted
            font.family: win.uiFont
            font.pixelSize: 12
          }
        }

        Item { width: Math.max(8, mainCol.width - 490); height: 1 }

        Rectangle {
          anchors.verticalCenter: parent.verticalCenter
          width: statusPill.implicitWidth + 16
          height: 28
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
      }

      // ---- Connections Section ------------------------------------------
      Row {
        width: parent.width
        spacing: 10

        Text {
          anchors.verticalCenter: parent.verticalCenter
          textFormat: Text.PlainText
          text: "CONNECTIONS"
          color: win.accentYellow
          font.family: win.uiFont
          font.pixelSize: 12
          font.bold: true
          font.letterSpacing: 1.5
        }

        Item { width: Math.max(8, parent.width - 210); height: 1 }

        NeoButton {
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

        Row {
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

          Item { width: Math.max(8, parent.width - 420); height: 1 }

          NeoButton {
            text: "Save Client"
            fill: win.accentMint
            onClicked: win.runAction([
              "add-client",
              addHostInput.text.trim(),
              addPortInput.text.trim() || "4242",
              win.newPosition,
              addIpsInput.text.trim()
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

          Row {
            width: parent.width
            spacing: 10

            Column {
              width: parent.width - posTag.width - toggleBtn.width - removeClientBtn.width - 30
              anchors.verticalCenter: parent.verticalCenter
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
              }
            }

            Rectangle {
              id: posTag
              anchors.verticalCenter: parent.verticalCenter
              width: 68
              height: 28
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

      // ---- Incoming Connections Section ---------------------------------
      Row {
        width: parent.width
        spacing: 10

        Text {
          anchors.verticalCenter: parent.verticalCenter
          textFormat: Text.PlainText
          text: "INCOMING CONNECTIONS"
          color: win.accentYellow
          font.family: win.uiFont
          font.pixelSize: 12
          font.bold: true
          font.letterSpacing: 1.5
        }

        Item { width: Math.max(8, parent.width - 285); height: 1 }

        NeoButton {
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

        Row {
          width: parent.width
          Item { width: Math.max(8, parent.width - 140); height: 1 }
          NeoButton {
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
