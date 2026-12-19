import Foundation

enum ErrorAPI: LocalizedError {
    case sinConfigurar
    case sesionVencida
    case servidor(Int, String)

    var errorDescription: String? {
        switch self {
        case .sinConfigurar: "Falta la dirección del server o iniciar sesión."
        case .sesionVencida: "Tu sesión venció. Volvé a iniciar sesión."
        case let .servidor(codigo, detalle): "El server respondió \(codigo): \(detalle)"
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
        let (datos, respuesta) = try await URLSession.shared.data(for: p)
        let codigo = (respuesta as? HTTPURLResponse)?.statusCode ?? 0
        if codigo == 401 { throw ErrorAPI.servidor(401, "Usuario o contraseña incorrectos") }
        guard (200 ..< 300).contains(codigo) else {
            throw ErrorAPI.servidor(codigo, String(data: datos, encoding: .utf8) ?? "")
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

    func enviar(_ p: URLRequest) async throws -> Data {
        let (datos, respuesta) = try await URLSession.shared.data(for: p)
        let codigo = (respuesta as? HTTPURLResponse)?.statusCode ?? 0
        if codigo == 401 { throw ErrorAPI.sesionVencida }
        guard (200 ..< 300).contains(codigo) else {
            throw ErrorAPI.servidor(codigo, String(data: datos, encoding: .utf8) ?? "")
        }
        return datos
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
        let (datos, respuesta) = try await URLSession.shared.data(for: p)
        let http = respuesta as? HTTPURLResponse
        let codigo = http?.statusCode ?? 0
        if codigo == 304, let guardados = await RespuestasGuardadas.shared.datos(clave) { return guardados }
        if codigo == 401 { throw ErrorAPI.sesionVencida }
        guard (200 ..< 300).contains(codigo) else {
            throw ErrorAPI.servidor(codigo, String(data: datos, encoding: .utf8) ?? "")
        }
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
        let (temporal, respuesta) = try await URLSession.shared.download(for: p)
        let codigo = (respuesta as? HTTPURLResponse)?.statusCode ?? 0
        guard (200 ..< 300).contains(codigo) else { throw ErrorAPI.servidor(codigo, "no se pudo bajar el audio") }
        let tipo = (respuesta as? HTTPURLResponse)?.mimeType ?? ""
        let extension_ = tipo.contains("mp4") || tipo.contains("m4a") ? "m4a" : tipo.contains("wav") ? "wav" : tipo.contains("mpeg") ? "mp3" : "audio"
        let destino = FileManager.default.temporaryDirectory.appending(path: "reunion-\(id).\(extension_)")
        try? FileManager.default.removeItem(at: destino)
        try FileManager.default.moveItem(at: temporal, to: destino)
        return destino
    }

    /// marcas y notas: los momentos marcados y lo que escribiste mientras grababas.
    @discardableResult
    func subir(archivo: URL, titulo: String?, marcas: [Marca] = [], notas: String = "") async throws -> Int {
        let limite = "Limite-\(UUID().uuidString)"
        var p = pedido("api/reuniones", metodo: "POST")
        p.timeoutInterval = 600
        p.setValue("multipart/form-data; boundary=\(limite)", forHTTPHeaderField: "Content-Type")

        var cabecera = Data()
        func agregar(_ s: String) { cabecera.append(Data(s.utf8)) }
        if let titulo, !titulo.isEmpty {
            agregar("--\(limite)\r\nContent-Disposition: form-data; name=\"titulo\"\r\n\r\n\(titulo)\r\n")
        }
        if !marcas.isEmpty, let datos = try? JSONEncoder().encode(marcas) {
            agregar("--\(limite)\r\nContent-Disposition: form-data; name=\"marcas\"\r\n\r\n\(String(decoding: datos, as: UTF8.self))\r\n")
        }
        if !notas.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            agregar("--\(limite)\r\nContent-Disposition: form-data; name=\"notas\"\r\n\r\n\(notas)\r\n")
        }
        let nombre = archivo.lastPathComponent.replacingOccurrences(of: "\"", with: "'")
        agregar("--\(limite)\r\nContent-Disposition: form-data; name=\"archivo\"; filename=\"\(nombre)\"\r\n")
        agregar("Content-Type: application/octet-stream\r\n\r\n")

        // El pedido se arma en un archivo temporal copiando el audio de a pedazos, y se sube desde ahí:
        // así una grabación de dos horas (o un video) no se carga entera en la memoria del iPhone.
        let temporal = FileManager.default.temporaryDirectory.appending(path: "subida-\(UUID().uuidString).tmp")
        defer { try? FileManager.default.removeItem(at: temporal) }
        let cabeceraLista = cabecera
        try await Task.detached(priority: .userInitiated) {
            FileManager.default.createFile(atPath: temporal.path(percentEncoded: false), contents: nil)
            let salida = try FileHandle(forWritingTo: temporal)
            defer { try? salida.close() }
            let entrada = try FileHandle(forReadingFrom: archivo)
            defer { try? entrada.close() }
            try salida.write(contentsOf: cabeceraLista)
            while let trozo = try entrada.read(upToCount: 1 << 20), !trozo.isEmpty {
                try salida.write(contentsOf: trozo)
            }
            try salida.write(contentsOf: Data("\r\n--\(limite)--\r\n".utf8))
        }.value

        let (datos, respuesta) = try await URLSession.shared.upload(for: p, fromFile: temporal)
        let codigo = (respuesta as? HTTPURLResponse)?.statusCode ?? 0
        if codigo == 401 { throw ErrorAPI.sesionVencida }
        guard (200 ..< 300).contains(codigo) else {
            throw ErrorAPI.servidor(codigo, String(data: datos, encoding: .utf8) ?? "")
        }
        struct Creada: Decodable { let id: Int }
        return (try? JSONDecoder().decode(Creada.self, from: datos))?.id ?? 0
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
        let (temporal, respuesta) = try await URLSession.shared.download(for: p)
        let codigo = (respuesta as? HTTPURLResponse)?.statusCode ?? 0
        if codigo == 401 { throw ErrorAPI.sesionVencida }
        guard (200 ..< 300).contains(codigo) else { throw ErrorAPI.servidor(codigo, "no se pudo bajar el archivo") }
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
