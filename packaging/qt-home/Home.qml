import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ApplicationWindow {
    id: window
    width: 800
    height: 600
    minimumWidth: 380
    minimumHeight: 420
    visible: true
    title: qsTr("Klicky Home")
    property bool lightAppearance: false
    color: lightAppearance ? "#faf6fc" : "#1d1b22"
    font.family: nunito.name
    font.pixelSize: 15
    readonly property color ink: lightAppearance ? "#30223a" : "#faf3ee"
    readonly property color muted: lightAppearance ? "#665575" : "#c5b9cf"
    readonly property color panel: lightAppearance ? "#f2eaf6" : "#252129"
    readonly property color hover: lightAppearance ? "#e9daef" : "#392d43"
    readonly property color accent: "#dfc1fa"
    readonly property color line: lightAppearance ? "#dacde3" : "#3c3443"
    readonly property color focusRing: lightAppearance ? "#633481" : "#fff3fa"
    readonly property color statusColor: home.outputAvailable
                                         ? (lightAppearance ? "#326543" : "#b8dec1")
                                         : (lightAppearance ? "#954411" : "#ffc692")
    FontLoader { id: nunito; source: "qrc:/Nunito.ttf" }
    readonly property bool canControl: home.confirmed && !home.writing
    onVisibilityChanged: home.setVisible(visible && visibility !== Window.Minimized)

    component ActionButton: Button {
        id: action
        property bool primary: false
        implicitHeight: 40
        horizontalPadding: 14
        font.bold: true
        contentItem: Text {
            text: action.text
            font: action.font
            color: action.enabled && action.primary ? "#271732" : window.ink
            opacity: action.enabled ? 1 : 0.45
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
        }
        background: Rectangle {
            radius: 10
            color: action.primary && action.enabled
                   ? (action.down ? "#c6a3e7" : window.accent)
                   : (action.hovered ? window.hover : window.panel)
            border.color: action.visualFocus ? window.focusRing : window.line
            border.width: action.visualFocus ? 2 : 1
        }
    }

    header: Rectangle {
        implicitHeight: 49
        color: window.color
        Rectangle {
            anchors.bottom: parent.bottom
            width: parent.width
            height: 1
            color: window.line
        }
        RowLayout {
            anchors.fill: parent
            anchors.leftMargin: 24
            anchors.rightMargin: 24
            spacing: 10
            Image {
                Layout.preferredWidth: 30
                Layout.preferredHeight: 30
                source: "qrc:/mascot-resting.png"
                sourceSize.width: 60
                fillMode: Image.PreserveAspectFit
                Accessible.ignored: true
            }
            Label {
                text: qsTr("Klicky")
                color: window.ink
                font.pixelSize: 20
                font.bold: true
            }
            Item { Layout.fillWidth: true }
            ActionButton {
                text: qsTr("Refresh status")
                onClicked: home.refresh()
            }
            ActionButton {
                text: "◐"
                Accessible.name: window.lightAppearance ? qsTr("Use dark appearance") : qsTr("Use light appearance")
                onClicked: window.lightAppearance = !window.lightAppearance
            }
        }
    }

    ScrollView {
        id: scroll
        anchors.fill: parent
        contentWidth: availableWidth
        contentHeight: body.implicitHeight + 48
        clip: true

        ColumnLayout {
            id: body
            x: 24
            y: 16
            width: scroll.availableWidth - 48
            spacing: 16

            RowLayout {
                Layout.fillWidth: true
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 2
                    Label {
                        text: qsTr("Home")
                        color: window.ink
                        font.pixelSize: 36
                        font.weight: Font.Black
                        Accessible.role: Accessible.Heading
                    }
                    Label {
                        Layout.fillWidth: true
                        text: qsTr("Your sound, playback and output.")
                        color: window.muted
                        wrapMode: Text.WordWrap
                    }
                }
                Rectangle {
                    implicitWidth: status.implicitWidth + 32
                    implicitHeight: 28
                    radius: height / 2
                    color: "transparent"
                    border.color: window.line
                    Row {
                        anchors.centerIn: parent
                        spacing: 7
                        Rectangle {
                            anchors.verticalCenter: parent.verticalCenter
                            width: 6
                            height: 6
                            radius: 3
                            color: window.statusColor
                        }
                        Label {
                            id: status
                            text: home.confirmed && !home.outputAvailable ? qsTr("Output unavailable") : home.playback
                            color: window.statusColor
                            font.pixelSize: 12
                            font.weight: Font.ExtraBold
                            Accessible.name: text
                        }
                    }
                }
            }

            GridLayout {
                id: panels
                Layout.fillWidth: true
                columns: window.width > 710 ? 2 : 1
                columnSpacing: 16
                rowSpacing: 16

                Rectangle {
                    Layout.fillWidth: true
                    Layout.preferredWidth: 430
                    Layout.preferredHeight: panels.columns === 2 ? Math.max(346, controls.implicitHeight) : 215
                    color: "#261533"
                    clip: true
                    Image {
                        anchors.fill: parent
                        source: "qrc:/home-cover.png"
                        sourceSize.width: 960
                        horizontalAlignment: Image.AlignRight
                        fillMode: Image.PreserveAspectCrop
                        Accessible.ignored: true
                    }
                    Rectangle {
                        anchors.fill: parent
                        gradient: Gradient {
                            orientation: Gradient.Horizontal
                            GradientStop { position: 0; color: "#eb21132e" }
                            GradientStop { position: 0.46; color: "#a521132e" }
                            GradientStop { position: 0.78; color: "#0021132e" }
                        }
                    }
                    Rectangle {
                        anchors.fill: parent
                        color: "transparent"
                        border.color: "#6a4878"
                    }
                    ColumnLayout {
                        anchors.left: parent.left
                        anchors.leftMargin: 24
                        anchors.verticalCenter: parent.verticalCenter
                        width: parent.width * 0.50
                        spacing: 8
                        Label {
                            text: qsTr("Selected sound pack")
                            color: window.accent
                            font.pixelSize: 12
                            font.bold: true
                            font.letterSpacing: 1.2
                            font.capitalization: Font.AllUppercase
                        }
                        Label {
                            Layout.fillWidth: true
                            text: home.pack === "eg-oreo" ? qsTr("Oreo") : home.pack || qsTr("Sound pack unconfirmed")
                            color: "#fff7ef"
                            font.pixelSize: panels.columns === 2 ? 42 : 32
                            font.weight: Font.Black
                            wrapMode: Text.Wrap
                            Accessible.role: Accessible.Heading
                            Accessible.name: qsTr("Sound pack: %1").arg(text)
                        }
                        Label {
                            Layout.fillWidth: true
                            visible: home.pack === "eg-oreo"
                            text: qsTr("A rounded tap with a soft return.")
                            color: "#f3e5f4"
                            wrapMode: Text.WordWrap
                        }
                    }
                }

                Frame {
                    id: controls
                    Layout.fillWidth: true
                    Layout.preferredWidth: 222
                    Layout.alignment: Qt.AlignTop
                    Layout.minimumHeight: panels.columns === 2 ? 346 : 0
                    padding: 12
                    background: Rectangle {
                        radius: 16
                        color: window.panel
                        border.color: window.line
                    }
                    contentItem: ColumnLayout {
                        spacing: 10
                        Label {
                            text: qsTr("Playback")
                            color: window.ink
                            font.bold: true
                            font.pixelSize: 21
                            Accessible.role: Accessible.Heading
                        }
                        Label {
                            Layout.fillWidth: true
                            text: !home.confirmed ? qsTr("Refresh status before using playback controls.")
                                  : !home.outputAvailable ? qsTr("Keyboard playback is waiting for an audio output.")
                                  : home.paused ? qsTr("Keyboard playback is paused.")
                                  : home.volume === 0 ? qsTr("Keyboard playback is muted.")
                                  : qsTr("Keyboard playback is enabled.")
                            color: window.muted
                            wrapMode: Text.WordWrap
                            Accessible.name: text
                        }
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 7
                            ActionButton {
                                Layout.fillWidth: true
                                primary: home.outputAvailable
                                text: home.paused ? qsTr("Resume") : qsTr("Pause")
                                enabled: window.canControl && (!home.paused || home.outputAvailable)
                                onClicked: home.togglePause()
                            }
                            ActionButton {
                                Layout.fillWidth: true
                                text: home.confirmed && home.volume === 0 ? qsTr("Unmute") : qsTr("Mute")
                                enabled: window.canControl
                                onClicked: home.toggleMute()
                            }
                        }
                        RowLayout {
                            Layout.fillWidth: true
                            Label {
                                Layout.fillWidth: true
                                text: qsTr("Volume")
                                color: window.ink
                                font.bold: true
                            }
                            Label {
                                text: home.confirmed ? qsTr("%1%").arg(volume.value) : qsTr("Unconfirmed")
                                color: window.muted
                                Accessible.name: !home.confirmed ? qsTr("Volume unconfirmed")
                                                 : volume.value === home.volume ? qsTr("Confirmed volume: %1%").arg(home.volume)
                                                 : qsTr("Proposed volume: %1%. Confirmed volume: %2%").arg(volume.value).arg(home.volume)
                            }
                        }
                        Slider {
                            id: volume
                            Layout.fillWidth: true
                            from: 0
                            to: 100
                            stepSize: 1
                            enabled: window.canControl
                            Accessible.name: qsTr("Volume percent")
                            background: Rectangle {
                                x: volume.leftPadding
                                y: volume.topPadding + (volume.availableHeight - height) / 2
                                width: volume.availableWidth
                                height: 6
                                radius: 3
                                color: "#49414f"
                                Rectangle {
                                    width: volume.visualPosition * parent.width
                                    height: parent.height
                                    radius: 3
                                    color: window.accent
                                }
                            }
                            handle: Rectangle {
                                x: volume.leftPadding + volume.visualPosition * (volume.availableWidth - width)
                                y: volume.topPadding + (volume.availableHeight - height) / 2
                                implicitWidth: 16
                                implicitHeight: 16
                                radius: 8
                                color: window.accent
                                border.color: volume.visualFocus ? window.focusRing : "#705488"
                                border.width: volume.visualFocus ? 3 : 1
                            }
                        }
                        ActionButton {
                            Layout.fillWidth: true
                            text: qsTr("Apply volume")
                            enabled: window.canControl && volume.value !== home.volume
                            onClicked: home.setVolume(volume.value)
                        }
                        Rectangle {
                            Layout.fillWidth: true
                            Layout.preferredHeight: 1
                            color: window.line
                        }
                        Label {
                            text: qsTr("Audio output")
                            color: window.ink
                            font.bold: true
                            Accessible.role: Accessible.Heading
                        }
                        Frame {
                            Layout.fillWidth: true
                            padding: 9
                            background: Rectangle {
                                radius: 9
                                color: window.color
                                border.color: window.line
                            }
                            contentItem: Label {
                                text: home.output
                                color: window.ink
                                wrapMode: Text.Wrap
                                Accessible.name: qsTr("Output: %1").arg(text)
                            }
                        }
                        ActionButton {
                            Layout.fillWidth: true
                            visible: home.confirmed && home.canRetry && !home.outputAvailable
                            primary: true
                            text: qsTr("Retry output")
                            enabled: window.canControl
                            onClicked: home.retryOutput()
                        }
                        Label {
                            Layout.fillWidth: true
                            visible: text.length > 0
                            text: home.notice
                            color: window.statusColor
                            wrapMode: Text.WordWrap
                            Accessible.name: text
                        }
                    }
                }
            }
        }
    }

    Connections {
        target: home
        property bool wasConfirmed: false
        property bool wasWriting: false
        property int previousVolume: -1
        function onChanged() {
            if (home.confirmed && (!wasConfirmed || (wasWriting && !home.writing)
                    || (previousVolume >= 0 && volume.value === previousVolume))) {
                volume.value = home.volume
            }
            previousVolume = home.volume
            wasConfirmed = home.confirmed
            wasWriting = home.writing
        }
    }
}
