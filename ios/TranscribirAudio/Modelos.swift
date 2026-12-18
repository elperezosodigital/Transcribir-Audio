import Foundation
import SwiftUI

enum EstadoReunion: String, Codable {
    case pendiente, descargando, transcribiendo, resumiendo, listo, error, borrada

    /// Si el server agrega un estado nuevo, la app no se rompe: lo muestra como "en cola".
    init(from decoder: Decoder) throws {
        let valor = try decoder.singleValueContainer().decode(String.self)
        self = EstadoReunion(rawValue: valor) ?? .pendiente
    }

    var texto: String {
        switch self {
        case .pendiente: "En cola"
        case .descargando: "Bajando de Plaud"
        case .transcribiendo: "Transcribiendo"
        case .resumiendo: "Resumiendo"
        case .listo: "Lista"
        case .error: "Error"
        case .borrada: "Borrada"
        }
    }

    var enProceso: Bool { [.pendiente, .descargando, .transcribiendo, .resumiendo].contains(self) }
}

struct ResumenReunion: Codable, Identifiable, Hashable {
    let id: Int
    let origen: String
    let titulo: String
    let grabadaEn: String?
    let duracionSeg: Int?
    let estado: EstadoReunion
    let idioma: String?
    let actualizadaEn: String
    let vistaPrevia: String?
    let clienteId: Int?
    let etiquetas: [String]?

    enum CodingKeys: String, CodingKey {
        case id, origen, titulo, estado, idioma, etiquetas
        case clienteId = "cliente_id"
        case grabadaEn = "grabada_en"
        case duracionSeg = "duracion_seg"
        case actualizadaEn = "actualizada_en"
        case vistaPrevia = "vista_previa"
    }
}

struct Segmento: Codable, Hashable, Identifiable {
    let inicio: Double
    let fin: Double
    let texto: String
    /// 0, 1, 2... según quién habla (nil si el server no separó las voces)
    let hablante: Int?
    var id: Double { inicio }
}

/// Un nodo del mapa mental: el tema central y sus ramas.
struct NodoMapa: Codable, Identifiable {
    var id = UUID()
    let texto: String
    let hijos: [NodoMapa]

    enum CodingKeys: String, CodingKey { case texto, hijos }
}

struct Plantilla: Codable, Identifiable, Hashable {
    let id: String
    let nombre: String
    let descripcion: String
}

struct PreguntaIA: Codable, Identifiable {
    let id: Int
    let pregunta: String
    let respuesta: String?
    let estado: String
    var pendiente: Bool { estado == "pendiente" || estado == "pensando" }
}

enum ColoresHablantes {
    static let lista: [Color] = [.blue, .orange, .green, .purple, .pink, .teal, .brown, .indigo]
    static func color(_ hablante: Int?) -> Color {
        guard let h = hablante else { return .secondary }
        return lista[h % lista.count]
    }
}

struct Reunion: Codable, Identifiable {
    let id: Int
    let origen: String
    let titulo: String
    let grabadaEn: String?
    let duracionSeg: Int?
    let estado: EstadoReunion
    let error: String?
    let idioma: String?
    let segmentos: [Segmento]
    let resumen: String?
    let creadaEn: String
    let tieneAudio: Bool
    let hablantes: [String: String]?
    let mapa: NodoMapa?
    let plantilla: String?
    let instrucciones: String?
    let personas: Int?
    // Puntos clave, capítulos, datos de la obra, etiquetas, marcas, notas y cliente
    let puntos: [Punto]?
    let capitulos: [Capitulo]?
    let datos: DatosObra?
    let etiquetas: [String]?
    let marcas: [Marca]?
    let notas: String?
    let clienteId: Int?
    let cliente: String?
    /// nil = nunca se sacaron | pendiente | listo | error
    let puntosEstado: String?
    let fotos: [FotoReunion]?
    /// Las voces de esta reunión que tienen huella: al nombrarlas, el server las recuerda
    let vocesReconocibles: [String]?

    enum CodingKeys: String, CodingKey {
        case id, origen, titulo, estado, error, idioma, segmentos, resumen, hablantes, mapa, plantilla, instrucciones, personas
        case puntos, capitulos, datos, etiquetas, marcas, notas, cliente, fotos
        case vocesReconocibles = "voces_reconocibles"
        case clienteId = "cliente_id"
        case puntosEstado = "puntos_estado"
        case grabadaEn = "grabada_en"
        case duracionSeg = "duracion_seg"
        case creadaEn = "creada_en"
        case tieneAudio = "tiene_audio"
    }

    /// Las voces que encontró el server, en orden: [0, 1, 2]
    var listaHablantes: [Int] { Array(Set(segmentos.compactMap(\.hablante))).sorted() }

    func nombre(de hablante: Int) -> String {
        if let n = hablantes?[String(hablante)], !n.isEmpty { return n }
        return "Persona \(hablante + 1)"
    }
}

struct EstadoServidor: Codable {
    let ultimaRevision: String?
    let ultimoError: String?
    let trabajandoEn: String?
    let pendientes: Int
    let plaudConectado: Bool?

    enum CodingKeys: String, CodingKey {
        case pendientes
        case plaudConectado = "plaud_conectado"
        case ultimaRevision = "ultima_revision"
        case ultimoError = "ultimo_error"
        case trabajandoEn = "trabajando_en"
    }
}

enum Formato {
    /// Saca las muletillas (um, uh, eh, mm...) y las palabras repetidas seguidas ("the the").
    /// Solo cambia lo que se muestra: la transcripción original queda igual en el server.
    static func sinMuletillas(_ texto: String) -> String {
        var t = texto
        let sonidos = #"(?i),?\s*(?<![\p{L}'])(?:u+m+|u+h+|u+h+m+|e+r+m+|h+m+|m+h*m+|e+h+|a+h+|e+m+)(?![\p{L}'])[,.]?\s*"#
        t = t.replacingOccurrences(of: sonidos, with: " ", options: .regularExpression)
        let repetidas = #"(?i)\b(\p{L}+)(?:[\s,]+\1\b)+"#
        t = t.replacingOccurrences(of: repetidas, with: "$1", options: .regularExpression)
        t = t.replacingOccurrences(of: #"\s{2,}"#, with: " ", options: .regularExpression)
        t = t.trimmingCharacters(in: .whitespaces)
        t = t.replacingOccurrences(of: #"\s+([,.?!])"#, with: "$1", options: .regularExpression)
        if let primera = t.first, primera.isLowercase, texto.first?.isUppercase == true {
            t = primera.uppercased() + t.dropFirst()
        }
        return t
    }

    static func duracion(_ segundos: Int?) -> String {
        guard let s = segundos, s > 0 else { return "" }
        let h = s / 3600, m = (s % 3600) / 60
        return h > 0 ? "\(h) h \(m) min" : "\(max(m, 1)) min"
    }

    static func marca(_ segundos: Double) -> String {
        let s = Int(segundos)
        let h = s / 3600, m = (s % 3600) / 60, sec = s % 60
        return h > 0 ? String(format: "%d:%02d:%02d", h, m, sec) : String(format: "%02d:%02d", m, sec)
    }

    private static let isoConZona: ISO8601DateFormatter = {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime]
        return f
    }()

    private static let isoSinZona: DateFormatter = {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.timeZone = TimeZone(identifier: "UTC")
        f.dateFormat = "yyyy-MM-dd'T'HH:mm:ss"
        return f
    }()

    static func fecha(_ texto: String?) -> Date? {
        guard let texto else { return nil }
        if let d = isoConZona.date(from: texto) { return d }
        return isoSinZona.date(from: String(texto.prefix(19)))
    }

    static func fechaLegible(_ texto: String?) -> String {
        guard let d = fecha(texto) else { return "" }
        return d.formatted(.dateTime.day().month(.abbreviated).year().hour().minute())
    }
}
