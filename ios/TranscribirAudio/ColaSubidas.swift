import Foundation
import Observation

/// Grabaciones que no se pudieron mandar al server (sin señal en la obra, server apagado...).
/// Se guardan en el iPhone y se vuelven a mandar solas al abrir la app o al refrescar la lista.
@MainActor
@Observable
final class ColaSubidas {
    static let shared = ColaSubidas()

    struct Pendiente: Codable, Identifiable {
        var id: String
        var archivo: String  // nombre del audio dentro de la carpeta de la cola
        var titulo: String?
        var marcas: [Marca]
        var notas: String
        var fotos: [FotoPendiente]
        var creada: Date
    }

    struct FotoPendiente: Codable {
        var archivo: String
        var seg: Double?
    }

    private(set) var pendientes: [Pendiente] = []
    private(set) var mandando = false

    private let carpeta: URL = {
        let c = URL.documentsDirectory.appending(path: "Sin enviar")
        try? FileManager.default.createDirectory(at: c, withIntermediateDirectories: true)
        return c
    }()

    private var indice: URL { carpeta.appending(path: "cola.json") }

    private init() {
        if let datos = try? Data(contentsOf: indice),
           let lista = try? JSONDecoder().decode([Pendiente].self, from: datos) {
            pendientes = lista
        }
    }

    private func guardarIndice() {
        if let datos = try? JSONEncoder().encode(pendientes) { try? datos.write(to: indice, options: .atomic) }
    }

    /// id: el del envío que quedó a medias, para seguirlo desde donde se cortó.
    /// Guarda una grabación para mandarla más tarde (copia el audio y las fotos a la carpeta de la cola).
    func agregar(audio: URL, titulo: String?, marcas: [Marca], notas: String, fotos: [(Data, Double?)],
                 id: String = UUID().uuidString) throws {
        let nombre = "\(id).\(audio.pathExtension.isEmpty ? "m4a" : audio.pathExtension)"
        try FileManager.default.copyItem(at: audio, to: carpeta.appending(path: nombre))
        var guardadas: [FotoPendiente] = []
        for (i, foto) in fotos.enumerated() {
            let archivo = "\(id)-foto\(i).jpg"
            try foto.0.write(to: carpeta.appending(path: archivo))
            guardadas.append(FotoPendiente(archivo: archivo, seg: foto.1))
        }
        pendientes.append(Pendiente(id: id, archivo: nombre, titulo: titulo, marcas: marcas, notas: notas,
                                    fotos: guardadas, creada: Date()))
        guardarIndice()
    }

    /// Intenta mandar todo lo que quedó guardado. Devuelve cuántas grabaciones se mandaron.
    @discardableResult
    func mandar(con api: API) async -> Int {
        guard !mandando, !pendientes.isEmpty else { return 0 }
        mandando = true
        defer { mandando = false }
        var mandadas = 0
        for p in pendientes {
            do {
                let audio = carpeta.appending(path: p.archivo)
                // el nombre del archivo conserva la extensión, que el server usa para reconocer el formato
                let id = try await api.subir(archivo: audio, titulo: p.titulo, marcas: p.marcas, notas: p.notas,
                                             subida: p.id)
                for f in p.fotos {
                    if let datos = try? Data(contentsOf: carpeta.appending(path: f.archivo)) {
                        try? await api.subirFoto(id, jpeg: datos, seg: f.seg)
                    }
                }
                quitar(p)
                mandadas += 1
            } catch {
                break  // sigue sin conexión: se reintenta la próxima vez
            }
        }
        return mandadas
    }

    func descartar(_ p: Pendiente) { quitar(p) }

    private func quitar(_ p: Pendiente) {
        try? FileManager.default.removeItem(at: carpeta.appending(path: p.archivo))
        for f in p.fotos { try? FileManager.default.removeItem(at: carpeta.appending(path: f.archivo)) }
        pendientes.removeAll { $0.id == p.id }
        guardarIndice()
    }
}
