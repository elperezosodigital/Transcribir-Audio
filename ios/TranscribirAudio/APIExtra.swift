import Foundation

/// Lo que se sumó de otros transcriptores: puntos clave y pendientes, clientes, vocabulario,
/// correcciones, búsqueda en todas las grabaciones y mensaje de seguimiento.
extension API {
    private func conJSON(_ ruta: String, metodo: String, _ cuerpo: [String: Any]) throws -> URLRequest {
        var p = pedido(ruta, metodo: metodo)
        p.setValue("application/json", forHTTPHeaderField: "Content-Type")
        p.httpBody = try JSONSerialization.data(withJSONObject: cuerpo)
        return p
    }

    // MARK: Puntos clave y pendientes

    /// Pide al server que (vuelva a) sacar tareas, decisiones, fechas, capítulos y datos de la obra.
    func sacarPuntos(_ id: Int) async throws {
        _ = try await enviar(pedido("api/reuniones/\(id)/puntos", metodo: "POST"))
    }

    func agregarPunto(_ id: Int, tipo: String, texto: String, fecha: String? = nil, inicio: Double? = nil) async throws {
        var cuerpo: [String: Any] = ["tipo": tipo, "texto": texto]
        if let fecha { cuerpo["fecha"] = fecha }
        if let inicio { cuerpo["inicio"] = inicio }
        _ = try await enviar(try conJSON("api/reuniones/\(id)/puntos/nuevo", metodo: "POST", cuerpo))
    }

    func marcarPunto(_ id: Int, hecho: Bool) async throws {
        _ = try await enviar(try conJSON("api/puntos/\(id)", metodo: "PATCH", ["hecho": hecho]))
    }

    func borrarPunto(_ id: Int) async throws {
        _ = try await enviar(pedido("api/puntos/\(id)", metodo: "DELETE"))
    }

    /// Tareas de todas las reuniones juntas.
    func pendientes(todas: Bool = false) async throws -> [Punto] {
        try await json(pedido("api/pendientes", consulta: [URLQueryItem(name: "todas", value: todas ? "true" : "false")]))
    }

    /// Pide un borrador de mensaje para el cliente; aparece como una respuesta más en la pestaña Chat.
    func pedirSeguimiento(_ id: Int, idioma: String) async throws {
        _ = try await enviar(pedido("api/reuniones/\(id)/seguimiento", metodo: "POST",
                                    consulta: [URLQueryItem(name: "idioma", value: idioma)]))
    }

    // MARK: Marcas, notas y cliente de una reunión

    func guardarMarcas(_ id: Int, _ marcas: [Marca]) async throws {
        let lista = marcas.map { ["seg": $0.seg, "nota": $0.nota] as [String: Any] }
        _ = try await enviar(try conJSON("api/reuniones/\(id)", metodo: "PATCH", ["marcas": lista]))
    }

    func guardarNotas(_ id: Int, _ notas: String) async throws {
        _ = try await enviar(try conJSON("api/reuniones/\(id)", metodo: "PATCH", ["notas": notas]))
    }

    /// cliente nil = sin cliente
    func asignarCliente(_ id: Int, cliente: Int?) async throws {
        _ = try await enviar(try conJSON("api/reuniones/\(id)", metodo: "PATCH", ["cliente_id": cliente ?? 0]))
    }

    // MARK: Corregir palabras y vocabulario

    /// Buscar y reemplazar en toda la reunión. Devuelve cuántos cambios hizo.
    func corregir(_ id: Int, buscar: String, por: String, recordar: Bool) async throws -> Int {
        struct Respuesta: Decodable { let cambios: Int }
        let r: Respuesta = try await json(try conJSON("api/reuniones/\(id)/corregir", metodo: "POST",
                                                      ["buscar": buscar, "por": por, "recordar": recordar]))
        return r.cambios
    }

    func vocabulario() async throws -> VocabularioUsuario {
        try await json(pedido("api/vocabulario"))
    }

    func guardarVocabulario(_ v: VocabularioUsuario) async throws -> VocabularioUsuario {
        let reemplazos = v.reemplazos.map { ["de": $0.de, "a": $0.a] }
        return try await json(try conJSON("api/vocabulario", metodo: "PUT", ["palabras": v.palabras, "reemplazos": reemplazos]))
    }

    // MARK: Buscar en todas las grabaciones

    func buscarEnTodo(_ texto: String) async throws -> [ResultadoBusqueda] {
        try await json(pedido("api/buscar", consulta: [URLQueryItem(name: "q", value: texto)]))
    }

    // MARK: Clientes

    func clientes() async throws -> [Cliente] {
        try await json(pedido("api/clientes"))
    }

    func fichaCliente(_ id: Int) async throws -> FichaCliente {
        try await json(pedido("api/clientes/\(id)"))
    }

    func crearCliente(nombre: String) async throws {
        _ = try await enviar(try conJSON("api/clientes", metodo: "POST", ["nombre": nombre]))
    }

    func guardarCliente(_ id: Int, nombre: String, notas: String, idioma: String, palabras: String) async throws {
        _ = try await enviar(try conJSON("api/clientes/\(id)", metodo: "PATCH",
                                         ["nombre": nombre, "notas": notas, "idioma": idioma, "palabras": palabras]))
    }

    func borrarCliente(_ id: Int) async throws {
        _ = try await enviar(pedido("api/clientes/\(id)", metodo: "DELETE"))
    }
}
