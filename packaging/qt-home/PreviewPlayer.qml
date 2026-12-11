import QtQuick
import QtMultimedia

Item {
    id: preview
    readonly property bool playing: sink.item ? sink.item.playing : false
    property string route: ""
    property string notice: ""
    property QtObject controller: null
    property bool requested: false

    function cancel() {
        requested = false
        if (sink.item) sink.item.stop()
    }

    function playPack(pack, percent) {
        cancel()
        const device = controller.previewDevice()
        if (!device) {
            notice = qsTr("The confirmed Klicky output is unavailable for preview.")
            return
        }

        notice = ""
        const endpoint = controller.previewEndpoint
        if (route !== endpoint) {
            // Older Qt versions keep the existing audio sink when audioDevice changes.
            sink.active = false
            route = endpoint
        }
        sink.active = true
        sink.item.audioDevice = device
        sink.item.volume = percent / 100
        sink.item.source = "qrc:/samples/" + pack + ".wav"
        requested = true
        playIfReady()
    }

    function playIfReady() {
        if (!requested || !sink.item) return
        if (sink.item.status === SoundEffect.Error) {
            cancel()
            notice = qsTr("Could not play the sample on the confirmed Klicky output.")
        } else if (sink.item.status === SoundEffect.Ready) {
            if (controller.previewEndpoint !== route || controller.writing) {
                cancel()
                return
            }
            requested = false
            sink.item.play()
        }
    }

    Loader {
        id: sink
        active: false
        sourceComponent: SoundEffect { onStatusChanged: preview.playIfReady() }
    }

    Connections {
        target: preview.controller
        function onChanged() {
            if (preview.route !== preview.controller.previewEndpoint) {
                preview.cancel()
                sink.active = false
                preview.route = ""
            } else if (preview.controller.writing) {
                preview.cancel()
            }
        }
    }
}
