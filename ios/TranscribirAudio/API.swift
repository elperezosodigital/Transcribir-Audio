import Foundation

enum ErrorAPI: LocalizedError {
    case sinConfigurar
    case sesionVencida
    case servidor(Int, String)
    case serverApagado
    case claveRechazada
    case faltaClave

    var errorDescription: String? {
        switch self {
        case .sinConfigurar: "Falta la dirección del server o iniciar sesión."
        case .sesionVencida: "Tu sesión venció. Volvé a iniciar sesión."
        case let .servidor(codigo, detalle): detalle.isEmpty ? "El server respondió con el error \(codigo)." : detalle
        case .serverApagado: "El server no contesta en este momento. Probá de nuevo en un rato."
        case .claveRechazada: "El server no aceptó la clave de esta versión de la app. Actualizala desde TestFlight."
        case .faltaClave: "Esta versión de la app se compiló sin la clave de conexión."
        }
    }
}

struct SesionIniciada: Decodable {
    let token: String
    let usuario: String
    let nombre: String
    let esAdmin: Bool?
    /// La contraseña la puso el administrador: hay que elegir una propia antes de usar la app.
    let cambiarContrasena: Bool?

    enum CodingKeys: String, CodingKey {
        case token, usuario, nombre
        case esAdmin = "es_admin"
        case cambiarContrasena = "cambiar_contrasena"
    }
}

/// Guarda la última respuesta de los pedidos que la app repite seguido (la lista y la reunión abierta).
/// Si el server avisa que no cambió nada (304), se usa la guardada y no se vuelve a bajar.
actor RespuestasGuardadas {
    static let shared = RespuestasGuardadas()
    private var guardadas: [String: (etag: String, datos: Data)] = [:]
    private var orden: [String] = []

    func etag(_ clave: String) -> String? { guardadas[clave]?.etag }
    func datos(_ clave: String) -> Data? { guardadas[clave]?.datos }

    func guardar(_ clave: String, etag: String, datos: Data) {
        guardadas[clave] = (etag, datos)
        orden.removeAll { $0 == clave }
        orden.append(clave)
        while orden.count > 12 { guardadas[orden.removeFirst()] = nil }  // tope de memoria
    }

    func vaciar() {
        guardadas = [:]
        orden = []
    }
}

struct API {
    let base: URL
    let token: String

    init(ajustes: Ajustes) throws {
        guard let url = API.url(ajustes.direccion), !ajustes.token.isEmpty else { throw ErrorAPI.sinConfigurar }
        base = url
        token = ajustes.token
    }

    init(base: URL, token: String) {
        self.base = base
        self.token = token
    }

    static func url(_ direccion: String) -> URL? {
        guard let url = URL(string: direccion.trimmingCharacters(in: .whitespaces)), url.scheme != nil else { return nil }
        return url
    }

    /// Inicia sesión con usuario y contraseña; devuelve el token que se guarda en el llavero.
    static func iniciarSesion(direccion: String, usuario: String, contrasena: String) async throws -> SesionIniciada {
        guard let base = url(direccion) else { throw ErrorAPI.sinConfigurar }
        var p = URLRequest(url: base.appending(path: "api/login"))
        p.httpMethod = "POST"
        p.timeoutInterval = 30
        p.setValue("application/json", forHTTPHeaderField: "Content-Type")
        p.httpBody = try JSONEncoder().encode(["usuario": usuario, "contrasena": contrasena])
        try Conexion.autorizar(&p)
        let (datos, respuesta) = try await Conexion.sesion.data(for: p)
        do {
            try Conexion.revisar(respuesta, datos)
        } catch ErrorAPI.sesionVencida {
            throw ErrorAPI.servidor(401, "Usuario o contraseña incorrectos")
        }
        return try JSONDecoder().decode(SesionIniciada.self, from: datos)
    }

    func pedido(_ ruta: String, metodo: String = "GET", consulta: [URLQueryItem] = []) -> URLRequest {
        var componentes = URLComponents(url: base.appending(path: ruta), resolvingAgainstBaseURL: false)!
        if !consulta.isEmpty { componentes.queryItems = consulta }
        var p = URLRequest(url: componentes.url!)
        p.httpMethod = metodo
        p.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        p.timeoutInterval = 30
        return p
    }

    func enviar(_ pedidoOriginal: URLRequest) async throws -> Data {
        var p = pedidoOriginal
        try Conexion.autorizar(&p)
        let (datos, respuesta) = try await Conexion.sesion.data(for: p)
        try Conexion.revisar(respuesta, datos)
        return datos
    }

    /// Baja un archivo a la carpeta temporal. Cloudflare corta si el server tarda más de un par de minutos en
    /// empezar a contestar (pasa la primera vez que convierte un audio largo): el server sigue, y se vuelve a pedir.
    private func descargar(_ pedidoOriginal: URLRequest) async throws -> (URL, URLResponse) {
        var p = pedidoOriginal
        try Conexion.autorizar(&p)
        var intentos = 0
        while true {
            let (temporal, respuesta) = try await Conexion.sesion.download(for: p)
            intentos += 1
            if (respuesta as? HTTPURLResponse)?.statusCode == 524, intentos < 4 { continue }
            try Conexion.revisar(respuesta, nil)
            return (temporal, respuesta)
        }
    }

    func json<T: Decodable>(_ p: URLRequest) async throws -> T {
        try JSONDecoder().decode(T.self, from: try await enviar(p))
    }

    /// Como `enviar`, pero si el server dice que la respuesta es la misma de la última vez no la vuelve a bajar.
    func enviarSiCambio(_ pedidoOriginal: URLRequest) async throws -> Data {
        var p = pedidoOriginal
        let clave = "\(token.suffix(12))|\(p.url?.absoluteString ?? "")"
        p.cachePolicy = .reloadIgnoringLocalCacheData  // la memoria la maneja la app, no el sistema
        if let etag = await RespuestasGuardadas.shared.etag(clave) {
            p.setValue(etag, forHTTPHeaderField: "If-None-Match")
        }
        try Conexion.autorizar(&p)
        let (datos, respuesta) = try await Conexion.sesion.data(for: p)
        let http = respuesta as? HTTPURLResponse
        if http?.statusCode == 304, let guardados = await RespuestasGuardadas.shared.datos(clave) { return guardados }
        try Conexion.revisar(respuesta, datos)
        if let etag = http?.value(forHTTPHeaderField: "ETag") {
            await RespuestasGuardadas.shared.guardar(clave, etag: etag, datos: datos)
        }
        return datos
    }

    func reuniones(buscar: String? = nil) async throws -> [ResumenReunion] {
        let consulta = (buscar?.isEmpty == false) ? [URLQueryItem(name: "buscar", value: buscar)] : []
        return try JSONDecoder().decode([ResumenReunion].self,
                                        from: try await enviarSiCambio(pedido("api/reuniones", consulta: consulta)))
    }

    func reunion(_ id: Int) async throws -> Reunion {
        try JSONDecoder().decode(Reunion.self, from: try await datosReunion(id))
    }

    /// La reunión tal como la manda el server, para poder ver si cambió antes de volver a armarla.
    func datosReunion(_ id: Int) async throws -> Data {
        try await enviarSiCambio(pedido("api/reuniones/\(id)"))
    }

    func estado() async throws -> EstadoServidor {
        try await json(pedido("api/estado"))
    }

    func textoCompleto(_ id: Int) async throws -> String {
        String(decoding: try await enviarSiCambio(pedido("api/reuniones/\(id)/texto")), as: UTF8.self)
    }

    /// Baja el audio a un archivo temporal para reproducirlo.
    func bajarAudio(_ id: Int) async throws -> URL {
        var p = pedido("api/reuniones/\(id)/audio")
        p.timeoutInterval = 600
        let (temporal, respuesta) = try await descargar(p)
        let tipo = (respuesta as? HTTPURLResponse)?.mimeType ?? ""
        let extension_ = tipo.contains("mp4") || tipo.contains("m4a") ? "m4a" : tipo.contains("wav") ? "wav" : tipo.contains("mpeg") ? "mp3" : "audio"
        let destino = FileManager.default.temporaryDirectory.appending(path: "reunion-\(id).\(extension_)")
        try? FileManager.default.removeItem(at: destino)
        try FileManager.default.moveItem(at: temporal, to: destino)
        return destino
    }

    /// Sube un audio de a pedazos: por el túnel de Cloudflare un pedido no puede pasar de 100 MB, y así una
    /// grabación larga tampoco se carga entera en la memoria. Si se corta, sigue desde donde quedó.
    /// marcas y notas: los momentos marcados y lo que escribiste mientras grababas.
    /// subida: identifica este envío. Repetirlo con el mismo no crea la reunión dos veces.
    @discardableResult
    func subir(archivo: URL, titulo: String?, marcas: [Marca] = [], notas: String = "",
               subida: String = UUID().uuidString) async throws -> Int {
        struct Avance: Decodable { let recibido: UInt64; let id: Int? }
        struct Fin: Encodable {
            let archivo: String
            let bytes: UInt64
            let titulo: String?
            let marcas: [Marca]
            let notas: String
        }
        struct Creada: Decodable { let id: Int }

        let ruta = "api/subidas/\(subida.lowercased())"
        let entrada = try FileHandle(forReadingFrom: archivo)
        defer { try? entrada.close() }
        let total = try entrada.seekToEnd()
        var fallos = 0
        while true {
            do {
                let avance: Avance = try await json(pedido(ruta))
                if let id = avance.id { return id }
                var va = avance.recibido
                while va < total {
                    try entrada.seek(toOffset: va)
                    guard let pedazo = try entrada.read(upToCount: 16 << 20), !pedazo.isEmpty else { break }
                    var p = pedido(ruta, metodo: "PUT", consulta: [URLQueryItem(name: "desde", value: "\(va)")])
                    p.timeoutInterval = 300
                    p.setValue("application/octet-stream", forHTTPHeaderField: "Content-Type")
                    p.httpBody = pedazo
                    let nuevo: Avance = try await json(p)
                    va = nuevo.recibido
                    fallos = 0
                }
                var p = pedido("\(ruta)/terminar", metodo: "POST")
                p.setValue("application/json", forHTTPHeaderField: "Content-Type")
                p.httpBody = try JSONEncoder().encode(Fin(
                    archivo: archivo.lastPathComponent, bytes: total, titulo: titulo?.isEmpty == false ? titulo : nil,
                    marcas: marcas, notas: notas))
                let creada: Creada = try await json(p)
                return creada.id
            } catch {
                // 409: el server todavía estaba recibiendo el pedazo anterior; se le vuelve a preguntar por dónde va
                var reintentar = Conexion.esPasajero(error)
                if case ErrorAPI.servidor(409, _) = error { reintentar = true }
                fallos += 1
                guard reintentar, fallos < 4, (error as? URLError)?.code != .cancelled else { throw error }
                try await Task.sleep(for: .seconds(2 * fallos))
            }
        }
    }

    func renombrar(_ id: Int, titulo: String) async throws {
        var p = pedido("api/reuniones/\(id)", metodo: "PATCH")
        p.setValue("application/json", forHTTPHeaderField: "Content-Type")
        p.httpBody = try JSONEncoder().encode(["titulo": titulo])
        _ = try await enviar(p)
    }

    func reprocesar(_ id: Int, personas: Int? = nil) async throws {
        var p = pedido("api/reuniones/\(id)/reprocesar", metodo: "POST")
        if let personas {
            p.setValue("application/json", forHTTPHeaderField: "Content-Type")
            p.httpBody = try JSONEncoder().encode(["personas": personas])
        }
        _ = try await enviar(p)
    }

    // MARK: Hablantes, plantillas, preguntas y exportar

    /// Pone nombre a las voces: ["0": "Kamal"]. Un nombre vacío vuelve a "Persona N".
    func nombrarHablantes(_ id: Int, nombres: [String: String]) async throws {
        var p = pedido("api/reuniones/\(id)", metodo: "PATCH")
        p.setValue("application/json", forHTTPHeaderField: "Content-Type")
        p.httpBody = try JSONEncoder().encode(["hablantes": nombres])
        _ = try await enviar(p)
    }

    func plantillas() async throws -> [Plantilla] {
        try await json(pedido("api/plantillas"))
    }

    func rehacerResumen(_ id: Int, plantilla: String, instrucciones: String?) async throws {
        var p = pedido("api/reuniones/\(id)/resumen", metodo: "POST")
        p.setValue("application/json", forHTTPHeaderField: "Content-Type")
        var cuerpo = ["plantilla": plantilla]
        if let instrucciones { cuerpo["instrucciones"] = instrucciones }
        p.httpBody = try JSONEncoder().encode(cuerpo)
        _ = try await enviar(p)
    }

    func preguntas(_ id: Int) async throws -> [PreguntaIA] {
        try await json(pedido("api/reuniones/\(id)/preguntas"))
    }

    func preguntar(_ id: Int, _ pregunta: String) async throws {
        var p = pedido("api/reuniones/\(id)/preguntas", metodo: "POST")
        p.setValue("application/json", forHTTPHeaderField: "Content-Type")
        p.httpBody = try JSONEncoder().encode(["pregunta": pregunta])
        _ = try await enviar(p)
    }

    func borrarPreguntas(_ id: Int) async throws {
        _ = try await enviar(pedido("api/reuniones/\(id)/preguntas", metodo: "DELETE"))
    }

    /// Baja un archivo del server (PDF, Word, subtítulos...) con un nombre legible, listo para compartir.
    func bajarArchivo(_ ruta: String, consulta: [URLQueryItem] = [], nombre: String) async throws -> URL {
        var p = pedido(ruta, consulta: consulta)
        p.timeoutInterval = 300
        let (temporal, _) = try await descargar(p)
        let carpeta = FileManager.default.temporaryDirectory.appending(path: "exportar-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: carpeta, withIntermediateDirectories: true)
        let destino = carpeta.appending(path: nombre)
        try FileManager.default.moveItem(at: temporal, to: destino)
        return destino
    }

    func borrar(_ id: Int) async throws {
        _ = try await enviar(pedido("api/reuniones/\(id)", metodo: "DELETE"))
    }

    func cerrarSesion() async throws {
        _ = try await enviar(pedido("api/logout", metodo: "POST"))
    }

    func cambiarContrasena(actual: String, nueva: String) async throws {
        var p = pedido("api/contrasena", metodo: "POST")
        p.setValue("application/json", forHTTPHeaderField: "Content-Type")
        p.httpBody = try JSONEncoder().encode(["actual": actual, "nueva": nueva])
        _ = try await enviar(p)
    }

    func revisarAhora() async throws {
        _ = try await enviar(pedido("api/revisar", metodo: "POST"))
    }
}
