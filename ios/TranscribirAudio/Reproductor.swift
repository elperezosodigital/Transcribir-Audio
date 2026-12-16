import AVFoundation
import Observation

@Observable
final class Reproductor {
    private var jugador: AVAudioPlayer?
    private var reloj: Timer?

    private(set) var reproduciendo = false
    private(set) var tiempo: Double = 0
    private(set) var duracion: Double = 0
    var listo: Bool { jugador != nil }

    func cargar(_ archivo: URL) throws {
        try AVAudioSession.sharedInstance().setCategory(.playback, mode: .spokenAudio)
        try AVAudioSession.sharedInstance().setActive(true)
        let j = try AVAudioPlayer(contentsOf: archivo)
        j.enableRate = true
        j.prepareToPlay()
        jugador = j
        duracion = j.duration
    }

    func reproducir() {
        jugador?.play()
        reproduciendo = true
        reloj?.invalidate()
        reloj = Timer.scheduledTimer(withTimeInterval: 0.5, repeats: true) { [weak self] _ in
            guard let self, let j = self.jugador else { return }
            self.tiempo = j.currentTime
            if !j.isPlaying { self.reproduciendo = false }
        }
    }

    func alternar() {
        if reproduciendo { pausar() } else { reproducir() }
    }

    func pausar() {
        jugador?.pause()
        reproduciendo = false
    }

    func detener() {
        jugador?.stop()
        reloj?.invalidate()
        reproduciendo = false
    }

    func ir(a segundos: Double) {
        jugador?.currentTime = max(0, min(segundos, duracion))
        tiempo = jugador?.currentTime ?? 0
    }

    func saltar(_ segundos: Double) { ir(a: tiempo + segundos) }

    func segmentoActual(en segmentos: [Segmento]) -> Segmento? {
        guard reproduciendo else { return nil }
        return segmentos.last { $0.inicio <= tiempo }
    }
}
