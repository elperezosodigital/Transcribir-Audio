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
    /// Velocidad de reproducción: 1x, 1,25x, 1,5x, 2x o 0,75x
    private(set) var velocidad: Float = 1
    var textoVelocidad: String {
        velocidad == 1 ? "1x" : String(format: "%gx", velocidad)
    }

    func cambiarVelocidad() {
        let opciones: [Float] = [1, 1.25, 1.5, 2, 0.75]
        let actual = opciones.firstIndex(of: velocidad) ?? 0
        velocidad = opciones[(actual + 1) % opciones.count]
        jugador?.rate = velocidad
    }

    func cargar(_ archivo: URL) throws {
        try AVAudioSession.sharedInstance().setCategory(.playback, mode: .spokenAudio)
        try AVAudioSession.sharedInstance().setActive(true)
        let j = try AVAudioPlayer(contentsOf: archivo)
        j.enableRate = true
        j.rate = velocidad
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
