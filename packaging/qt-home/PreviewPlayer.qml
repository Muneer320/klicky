import QtQuick
import QtMultimedia

SoundEffect {
    id: preview
    property bool requested: false
    property string route: ""
    property string notice: ""
    property QtObject controller: null

    function cancel() {
        requested = false
        stop()
    }

    function playPack(pack, percent) {
        cancel()
        const device = controller.previewDevice()
        if (!device) {
            notice = qsTr("The confirmed Klicky output is unavailable for preview.")
            return
        }

        notice = ""
        route = controller.previewEndpoint
        audioDevice = device
        volume = percent / 100
        source = "qrc:/samples/" + pack + ".wav"
        requested = true
        playIfReady()
    }

    function playIfReady() {
        if (!requested) return
        if (status === SoundEffect.Error) {
            cancel()
            notice = qsTr("Could not play the sample on the confirmed Klicky output.")
        } else if (status === SoundEffect.Ready) {
            if (controller.previewEndpoint !== route || controller.writing) {
                cancel()
                return
            }
            requested = false
            preview.play()
        }
    }

    onStatusChanged: playIfReady()

    property QtObject routeMonitor: Connections {
        target: preview.controller
        function onChanged() {
            if (preview.route !== preview.controller.previewEndpoint || preview.controller.writing)
                preview.cancel()
        }
    }
}
