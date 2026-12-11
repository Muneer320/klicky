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
    color: "#1d1b22"
    readonly property color ink: "#faf3ee"
    readonly property color muted: "#c5b9cf"
    readonly property color accent: "#dfc1fa"
    readonly property color line: "#3c3443"
    readonly property color statusColor: home.confirmed ? "#b8dec1" : "#ffc692"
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
                   : (action.hovered ? "#392d43" : "#252129")
            border.color: action.visualFocus ? "#fff3fa" : window.line
            border.width: action.visualFocus ? 2 : 1
        }
    }

    header: Rectangle {
        implicitHeight: 58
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
            y: 22
            width: scroll.availableWidth - 48
            spacing: 16

            ColumnLayout {
                Layout.fillWidth: true
                spacing: 3
                Label {
                    text: qsTr("Home")
                    color: window.ink
                    font.pixelSize: 36
                    font.bold: true
                    Accessible.role: Accessible.Heading
                }
                Label {
                    Layout.fillWidth: true
                    text: qsTr("Your sound, playback and output.")
                    color: window.muted
                    wrapMode: Text.WordWrap
                }
            }

            GridLayout {
                id: panels
                Layout.fillWidth: true
                columns: body.width >= 620 ? 2 : 1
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
                            text: home.pack || qsTr("Sound pack unconfirmed")
                            color: window.ink
                            font.pixelSize: panels.columns === 2 ? 40 : 30
                            font.bold: true
                            wrapMode: Text.Wrap
                            Accessible.role: Accessible.Heading
                            Accessible.name: qsTr("Sound pack: %1").arg(text)
                        }
                    }
                }

                Frame {
                    id: controls
                    Layout.fillWidth: true
                    Layout.preferredWidth: 250
                    Layout.alignment: Qt.AlignTop
                    Layout.minimumHeight: panels.columns === 2 ? 346 : 0
                    padding: 16
                    background: Rectangle {
                        radius: 16
                        color: "#252129"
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
                            text: home.playback
                            color: window.statusColor
                            wrapMode: Text.WordWrap
                            Accessible.name: text
                        }
                        ActionButton {
                            Layout.fillWidth: true
                            primary: true
                            text: home.paused ? qsTr("Resume") : qsTr("Pause")
                            enabled: window.canControl
                            onClicked: home.togglePause()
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
                                border.color: volume.visualFocus ? "#fff3fa" : "#705488"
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
                        Label {
                            Layout.fillWidth: true
                            text: home.output
                            color: window.muted
                            wrapMode: Text.Wrap
                            Accessible.name: qsTr("Output: %1").arg(text)
                        }
                        Label {
                            Layout.fillWidth: true
                            visible: text.length > 0
                            text: home.notice
                            color: "#ffc692"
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
