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

    /// Saltar los silencios: cuando no habla nadie por más de 2 segundos, pasa a la frase siguiente.
    var saltarSilencios = false
    /// Tramos con voz (inicio y fin de cada frase de la transcripción), en orden
    @ObservationIgnored var tramos: [(inicio: Double, fin: Double)] = []
    /// Inicio de la frase que está sonando (nil si está en pausa). Solo cambia al pasar de una frase a otra:
    /// la transcripción se redibuja ahí, y no dos veces por segundo.
    private(set) var inicioSonando: Double?

    /// Si se está escuchando solo un pedacito (un precio), el segundo donde se frena solo
    private(set) var finTramo: Double?

    /// Cuántas frases empiezan antes o justo en el segundo t (búsqueda por mitades: no recorre toda la lista).
    private func frasesHasta(_ t: Double) -> Int {
        var bajo = 0, alto = tramos.count
        while bajo < alto {
            let medio = (bajo + alto) / 2
            if tramos[medio].inicio <= t { bajo = medio + 1 } else { alto = medio }
        }
        return bajo
    }

    private func actualizarFraseSonando() {
        var nuevo: Double?
        if reproduciendo {
            let n = frasesHasta(tiempo)
            nuevo = n > 0 ? tramos[n - 1].inicio : nil
        }
        if nuevo != inicioSonando { inicioSonando = nuevo }
    }

    private func saltarSilencioSiHace() {
        // en un pedacito no se salta nada: se pasaría de largo lo que se quiere confirmar
        guard saltarSilencios, finTramo == nil, let j = jugador, j.isPlaying, !tramos.isEmpty else { return }
        let t = j.currentTime
        let n = frasesHasta(t + 0.3)
        // las frases pueden pisarse un poco: se miran las últimas que ya empezaron
        if n > 0, tramos[max(0, n - 4) ..< n].contains(where: { t <= $0.fin + 0.3 }) { return }
        if n < tramos.count, tramos[n].inicio - t > 2 {
            j.currentTime = tramos[n].inicio - 0.3
        }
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
        actualizarFraseSonando()
        reloj?.invalidate()
        reloj = Timer.scheduledTimer(withTimeInterval: 0.5, repeats: true) { [weak self] _ in
            guard let self, let j = self.jugador else { return }
            self.saltarSilencioSiHace()
            self.tiempo = j.currentTime
            if let fin = self.finTramo, j.currentTime >= fin {
                self.finTramo = nil
                self.pausar()
                return
            }
            if !j.isPlaying {
                // terminó o lo cortó una llamada: se apaga el reloj para no gastar batería sin sonar nada
                self.reproduciendo = false
                self.finTramo = nil
                self.reloj?.invalidate()
                self.reloj = nil
            }
            self.actualizarFraseSonando()
        }
    }

    func alternar() {
        if reproduciendo { pausar() } else { reproducir() }
    }

    func pausar() {
        jugador?.pause()
        reloj?.invalidate()
        reloj = nil
        reproduciendo = false
        actualizarFraseSonando()
    }

    func detener() {
        jugador?.stop()
        reloj?.invalidate()
        reloj = nil
        reproduciendo = false
        actualizarFraseSonando()
    }

    /// Suena solo de `desde` a `hasta` y se frena. Moverse por la barra vuelve a la reproducción normal.
    func reproducirTramo(desde: Double, hasta: Double) {
        ir(a: desde)
        finTramo = hasta
        reproducir()
    }

    func ir(a segundos: Double) {
        finTramo = nil
        jugador?.currentTime = max(0, min(segundos, duracion))
        tiempo = jugador?.currentTime ?? 0
        actualizarFraseSonando()
    }

    func saltar(_ segundos: Double) { ir(a: tiempo + segundos) }

    func segmentoActual(en segmentos: [Segmento]) -> Segmento? {
        guard let inicio = inicioSonando else { return nil }
        return segmentos.first { $0.inicio == inicio }
    }
}
