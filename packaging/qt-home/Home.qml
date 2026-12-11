import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ApplicationWindow {
    id: window
    width: 800
    height: 600
    minimumWidth: 420
    minimumHeight: 420
    visible: true
    title: qsTr("Klicky Home")
    color: "#1d1b22"
    palette.windowText: "#f8f2ed"
    palette.text: "#f8f2ed"
    palette.button: "#383040"
    palette.buttonText: "#f8f2ed"
    palette.base: "#2c2832"
    palette.highlight: "#ddc3ff"
    palette.highlightedText: "#292035"
    onVisibilityChanged: home.setVisible(visible && visibility !== Window.Minimized)

    ScrollView {
        anchors.fill: parent
        contentWidth: availableWidth
        clip: true

        ColumnLayout {
            width: parent.width - 48
            x: 24
            y: 24
            spacing: 16

            RowLayout {
                Layout.fillWidth: true
                Label {
                    Layout.fillWidth: true
                    text: qsTr("Klicky Home")
                    font.pixelSize: 30
                    font.bold: true
                    Accessible.role: Accessible.Heading
                }
                Button {
                    id: refresh
                    text: qsTr("Refresh")
                    onClicked: home.refresh()
                }
            }

            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: 176
                radius: 16
                color: "#2c2236"
                border.color: "#584063"
                RowLayout {
                    anchors.fill: parent
                    anchors.margins: 18
                    ColumnLayout {
                        Layout.fillWidth: true
                        Label {
                            Layout.fillWidth: true
                            text: home.playback
                            color: home.confirmed ? "#b8dec1" : "#ffc692"
                            wrapMode: Text.WordWrap
                        }
                        Label {
                            Layout.fillWidth: true
                            text: home.pack || qsTr("Sound pack unconfirmed")
                            Accessible.name: qsTr("Sound pack: %1").arg(text)
                            font.pixelSize: 29
                            font.bold: true
                            wrapMode: Text.WordWrap
                        }
                    }
                    Image {
                        Layout.preferredWidth: Math.min(180, window.width * 0.27)
                        Layout.fillHeight: true
                        source: "qrc:/mascot-resting.png"
                        sourceSize.width: 360
                        fillMode: Image.PreserveAspectFit
                        Accessible.ignored: true
                    }
                }
            }

            Frame {
                Layout.fillWidth: true
                background: Rectangle {
                    radius: 16
                    color: "#242129"
                    border.color: "#38333f"
                }
                ColumnLayout {
                    width: parent.width
                    spacing: 10

                    Label {
                        text: qsTr("Playback and output")
                        font.pixelSize: 20
                        font.bold: true
                        Accessible.role: Accessible.Heading
                    }
                    Label {
                        Layout.fillWidth: true
                        text: home.output
                        Accessible.name: qsTr("Output: %1").arg(text)
                        wrapMode: Text.Wrap
                    }
                    Button {
                        text: home.paused ? qsTr("Resume") : qsTr("Pause")
                        enabled: home.confirmed && !home.writing
                        onClicked: home.togglePause()
                    }
                    Label {
                        text: home.confirmed ? qsTr("Confirmed volume: %1%").arg(home.volume)
                                             : qsTr("Volume unconfirmed")
                        Accessible.name: text
                    }
                    RowLayout {
                        Label { text: qsTr("Volume %") }
                        SpinBox {
                            id: volume
                            from: 0
                            to: 100
                            editable: true
                            enabled: home.confirmed && !home.writing
                            Accessible.name: qsTr("Volume percent")
                        }
                        Button {
                            text: qsTr("Apply volume")
                            enabled: home.confirmed && !home.writing && volume.value !== home.volume
                            onClicked: home.setVolume(volume.value)
                        }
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
            Item { Layout.preferredHeight: 24 }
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
