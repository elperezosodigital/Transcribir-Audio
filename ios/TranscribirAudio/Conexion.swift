import Foundation

/// Cómo llega la app al server: una dirección de internet (túnel de Cloudflare) que solo deja pasar los pedidos
/// con la clave de la app. Dirección y clave entran al compilar, desde Base.xcconfig y Claves.xcconfig.
enum Conexion {
    private static func dato(_ clave: String) -> String {
        (Bundle.main.object(forInfoDictionaryKey: clave) as? String ?? "").trimmingCharacters(in: .whitespaces)
    }

    static let host = dato("TranscribirServerHost").lowercased()
    private static let id = dato("TranscribirCFId")
    private static let secreto = dato("TranscribirCFSecreto")

    /// La dirección que trae la app. nil si se compiló sin una: ahí la escribe cada persona.
    static var direccion: String? { host.isEmpty ? nil : "https://\(host)" }

    /// Todos los pedidos salen por acá. No sigue redirecciones a otro lado: se llevarían la clave y la sesión.
    static let sesion = URLSession(configuration: .default, delegate: SinSalirDelServer(), delegateQueue: nil)

    /// Agrega la clave de Cloudflare, solo si el pedido va a la dirección de la app y por https.
    static func autorizar(_ p: inout URLRequest) throws {
        guard !host.isEmpty, p.url?.scheme == "https", p.url?.host()?.lowercased() == host else { return }
        guard !id.isEmpty, !secreto.isEmpty else { throw ErrorAPI.faltaClave }
        p.setValue(id, forHTTPHeaderField: "CF-Access-Client-Id")
        p.setValue(secreto, forHTTPHeaderField: "CF-Access-Client-Secret")
    }

    /// Revisa la respuesta. Las páginas (HTML) no son del server de Transcribir, que contesta datos: son de Cloudflare.
    static func revisar(_ respuesta: URLResponse, _ datos: Data?) throws {
        let http = respuesta as? HTTPURLResponse
        let codigo = http?.statusCode ?? 0
        if (200 ..< 300).contains(codigo) { return }
        let esPagina = http?.mimeType == "text/html"
        if codigo == 502 || codigo == 504 || (520 ... 530).contains(codigo) { throw ErrorAPI.serverApagado }
        if (300 ..< 400).contains(codigo) || (esPagina && (codigo == 401 || codigo == 403)) { throw ErrorAPI.claveRechazada }
        if codigo == 401 { throw ErrorAPI.sesionVencida }
        throw ErrorAPI.servidor(codigo, esPagina ? "" : detalle(datos))
    }

    /// El server explica los errores como {"detail": "..."}: se muestra solo el texto.
    private static func detalle(_ datos: Data?) -> String {
        guard let datos else { return "" }
        struct Detalle: Decodable { let detail: String }
        return (try? JSONDecoder().decode(Detalle.self, from: datos))?.detail ?? String(decoding: datos.prefix(300), as: UTF8.self)
    }

    /// Errores de conexión: vale la pena guardar la grabación y volver a intentar más tarde.
    static func esPasajero(_ error: Error) -> Bool {
        if case ErrorAPI.serverApagado = error { return true }
        return error is URLError
    }
}

private final class SinSalirDelServer: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        let mismo = request.url?.host() == task.originalRequest?.url?.host() && request.url?.scheme == task.originalRequest?.url?.scheme
        completionHandler(mismo ? request : nil)
    }
}
