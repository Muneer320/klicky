import QtQuick
import QtMultimedia

SoundEffect {
    id: preview
    property bool requested: false

    function playPack(pack, percent) {
        stop()
        volume = percent / 100
        source = "qrc:/samples/" + pack + ".wav"
        requested = true
        playIfReady()
    }

    function playIfReady() {
        if (requested && status === SoundEffect.Ready) {
            requested = false
            preview.play()
        }
    }

    onStatusChanged: playIfReady()
}
