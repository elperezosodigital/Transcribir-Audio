import Foundation

/// Un punto clave que la IA sacó de la grabación (o que escribiste a mano).
struct Punto: Codable, Identifiable, Hashable {
    let id: Int
    let reunionId: Int
    let tipo: String  // tarea | decision | pregunta | fecha
    let texto: String
    let quien: String?
    /// El plazo tal como se dijo ("el martes que viene")
    let cuando: String?
    /// AAAA-MM-DD, si se pudo calcular
    let fecha: String?
    /// HH:MM
    let hora: String?
    /// Segundo de la grabación de donde sale
    let inicio: Double?
    var hecho: Bool
    let manual: Bool
    /// Título de la reunión y nombre del cliente (solo vienen en las listas que juntan varias reuniones)
    let reunion: String?
    let cliente: String?
    /// La frase exacta de la grabación de donde sale
    let cita: String?

    enum CodingKeys: String, CodingKey {
        case id, tipo, texto, quien, cuando, fecha, hora, inicio, hecho, manual, reunion, cliente, cita
        case reunionId = "reunion_id"
    }

    /// La fecha (y la hora, si se dijo) en la zona horaria del iPhone.
    var dia: Date? {
        guard let fecha else { return nil }
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        if let hora {
            f.dateFormat = "yyyy-MM-dd HH:mm"
            return f.date(from: "\(fecha) \(hora)")
        }
        f.dateFormat = "yyyy-MM-dd"
        return f.date(from: fecha)
    }

    var fechaLegible: String? {
        guard let dia else { return cuando }
        let texto = hora == nil
            ? dia.formatted(.dateTime.weekday(.abbreviated).day().month(.abbreviated))
            : dia.formatted(.dateTime.weekday(.abbreviated).day().month(.abbreviated).hour().minute())
        return texto
    }

    var vencida: Bool {
        guard let dia, !hecho else { return false }
        return dia < Calendar.current.startOfDay(for: Date())
    }
}

struct Capitulo: Codable, Hashable, Identifiable {
    let inicio: Double
    let titulo: String
    var id: Double { inicio }
}

/// Un momento marcado como importante, al grabar o al escuchar.
struct Marca: Codable, Hashable, Identifiable {
    var seg: Double
    var nota: String
    var id: Double { seg }
}

struct DatosObra: Codable, Hashable {
    let cliente: String?
    let direccion: String?
    let presupuesto: String?
    let precioAcordado: String?
    let plazos: String?
    let proximaVisita: String?
    let ambientes: [String]?
    let materiales: [String]?
    let medidas: [String]?

    enum CodingKeys: String, CodingKey {
        case cliente, direccion, presupuesto, plazos, ambientes, materiales, medidas
        case precioAcordado = "precio_acordado"
        case proximaVisita = "proxima_visita"
    }

    var vacio: Bool {
        [cliente, direccion, presupuesto, precioAcordado, plazos, proximaVisita].allSatisfy { ($0 ?? "").isEmpty }
            && (ambientes ?? []).isEmpty && (materiales ?? []).isEmpty && (medidas ?? []).isEmpty
    }
}

struct Cliente: Codable, Identifiable, Hashable {
    let id: Int
    let nombre: String
    let notas: String?
    /// "es", "en" o nil = que el server lo detecte solo
    let idioma: String?
    /// Nombres y términos propios de este cliente, uno por línea
    let palabras: String?
    let instrucciones: String?
    let reuniones: Int?
    let pendientes: Int?
}

/// Todo lo de un cliente junto, para repasar antes de la próxima visita.
struct FichaCliente: Codable {
    let id: Int
    let nombre: String
    let notas: String?
    let idioma: String?
    let palabras: String?
    let instrucciones: String?
    let reuniones: [ResumenReunion]
    let pendientes: [Punto]
    let decisiones: [Punto]
    let preguntas: [Punto]
    let fechas: [Punto]
}

struct Reemplazo: Codable, Hashable, Identifiable {
    var de: String
    var a: String
    var id: String { de }
}

struct VocabularioUsuario: Codable {
    var palabras: String
    var reemplazos: [Reemplazo]
}

struct Coincidencia: Codable, Hashable, Identifiable {
    let inicio: Double
    let texto: String
    let quien: String?
    var id: Double { inicio }
}

/// Una reunión donde aparece lo buscado, con los momentos donde se dijo.
struct ResultadoBusqueda: Codable, Identifiable, Hashable {
    let id: Int
    let titulo: String
    let grabadaEn: String?
    let veces: Int
    let enTitulo: Bool
    let enResumen: Bool
    let coincidencias: [Coincidencia]

    enum CodingKeys: String, CodingKey {
        case id, titulo, veces, coincidencias
        case grabadaEn = "grabada_en"
        case enTitulo = "en_titulo"
        case enResumen = "en_resumen"
    }
}

/// Una foto de la obra, con el minuto de la grabación en que se sacó.
struct FotoReunion: Codable, Hashable, Identifiable {
    let id: Int
    let seg: Double?
    let nota: String?
}

/// De qué reunión (y de qué minuto) sale una respuesta sobre todas las grabaciones.
struct Fuente: Codable, Hashable {
    let id: Int
    let titulo: String
    let inicio: Double?
}

struct PreguntaGeneral: Codable, Identifiable {
    let id: Int
    let pregunta: String
    let respuesta: String?
    let fuentes: [Fuente]
    let estado: String
    var pendiente: Bool { estado == "pendiente" || estado == "pensando" }
}

/// Una persona cuya voz el server ya reconoce sola.
struct VozConocida: Codable, Identifiable, Hashable {
    let nombre: String
    let muestras: Int
    var id: String { nombre }
}
