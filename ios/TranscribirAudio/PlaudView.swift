import SwiftUI
import UIKit
import WebKit

// MARK: - Pedidos al server

struct Yo: Decodable {
    let usuario: String
    let nombre: String
    let esAdmin: Bool
    let plaudConectado: Bool

    enum CodingKeys: String, CodingKey {
        case usuario, nombre
        case esAdmin = "es_admin"
        case plaudConectado = "plaud_conectado"
    }
}

struct UsuarioEquipo: Decodable, Identifiable {
    let id: Int
    let usuario: String
    let nombre: String
    let esAdmin: Bool
    let cambiarContrasena: Bool
    let plaudConectado: Bool

    enum CodingKeys: String, CodingKey {
        case id, usuario, nombre
        case esAdmin = "es_admin"
        case cambiarContrasena = "cambiar_contrasena"
        case plaudConectado = "plaud_conectado"
    }
}

private struct DireccionPlaud: Decodable { let url: String }

extension API {
    func yo() async throws -> Yo {
        try await json(pedido("api/yo"))
    }

    /// El server arranca el inicio de sesión de Plaud para el usuario de esta sesión y devuelve la página de Plaud.
    func empezarPlaud() async throws -> URL {
        var p = pedido("api/plaud/conectar", metodo: "POST")
        p.timeoutInterval = 60
        let r: DireccionPlaud = try await json(p)
        guard let url = URL(string: r.url) else { throw ErrorAPI.servidor(500, "dirección de Plaud inválida") }
        return url
    }

    /// Le pasa al server la dirección a la que Plaud mandó al terminar (http://localhost:8199/auth/callback?...).
    func terminarPlaud(_ url: URL) async throws {
        var p = pedido("api/plaud/terminar", metodo: "POST")
        p.timeoutInterval = 120
        p.setValue("application/json", forHTTPHeaderField: "Content-Type")
        p.httpBody = try JSONEncoder().encode(["url": url.absoluteString])
        _ = try await enviar(p)
    }

    func desconectarPlaud() async throws {
        _ = try await enviar(pedido("api/plaud", metodo: "DELETE"))
    }

    func usuarios() async throws -> [UsuarioEquipo] {
        try await json(pedido("api/usuarios"))
    }

    func crearUsuario(usuario: String, nombre: String, contrasena: String, esAdmin: Bool) async throws {
        struct Nuevo: Encodable {
            let usuario: String, nombre: String, contrasena: String
            let es_admin: Bool
        }
        var p = pedido("api/usuarios", metodo: "POST")
        p.setValue("application/json", forHTTPHeaderField: "Content-Type")
        p.httpBody = try JSONEncoder().encode(Nuevo(usuario: usuario, nombre: nombre, contrasena: contrasena, es_admin: esAdmin))
        _ = try await enviar(p)
    }

    func contrasenaTemporal(usuario id: Int, contrasena: String) async throws {
        var p = pedido("api/usuarios/\(id)/contrasena", metodo: "POST")
        p.setValue("application/json", forHTTPHeaderField: "Content-Type")
        p.httpBody = try JSONEncoder().encode(["contrasena": contrasena])
        _ = try await enviar(p)
    }
}

/// Muestra el "detail" que manda el server en vez del JSON entero.
func mensajeDe(_ error: Error) -> String {
    if case let ErrorAPI.servidor(_, cuerpo) = error,
       let datos = cuerpo.data(using: .utf8),
       let json = try? JSONSerialization.jsonObject(with: datos) as? [String: Any],
       let detalle = json["detail"] as? String {
        return detalle
    }
    return error.localizedDescription
}

// MARK: - Mi Plaud

struct PlaudView: View {
    @Environment(Ajustes.self) private var ajustes
    @State private var conectado: Bool?
    @State private var paginaPlaud: PaginaPlaud?
    @State private var trabajando = false
    @State private var mensaje: String?
    @State private var error: String?
    @State private var confirmarDesconectar = false

    var body: some View {
        Form {
            Section {
                LabeledContent("Usuario de la app", value: "\(ajustes.nombre) (\(ajustes.usuario))")
                LabeledContent("Plaud") {
                    if let conectado { Text(conectado ? "Conectado" : "Sin conectar") } else { ProgressView() }
                }
            } footer: {
                Text("Las grabaciones de la cuenta de Plaud que conectes acá van a aparecer solo en la sesión de \(ajustes.nombre). Si es otra persona la que va a conectar su Plaud, que lo haga desde su propia sesión.")
            }

            Section {
                Button {
                    Task { await empezar() }
                } label: {
                    HStack {
                        Text(conectado == true ? "Conectar otra cuenta de Plaud" : "Conectar mi cuenta de Plaud")
                        if trabajando { Spacer(); ProgressView() }
                    }
                }
                .disabled(trabajando)
                if conectado == true {
                    Button("Desconectar Plaud", role: .destructive) { confirmarDesconectar = true }
                        .disabled(trabajando)
                }
                if let mensaje { Text(mensaje).font(.footnote).foregroundStyle(.green) }
                if let error { Text(error).font(.footnote).foregroundStyle(.red) }
            } footer: {
                Text("Se abre la página de Plaud: entrá con tu correo y contraseña de Plaud y tocá Permitir. Tenés 2 minutos.")
            }
        }
        .navigationTitle("Mi Plaud")
        .task { await cargar() }
        .sheet(item: $paginaPlaud) { pagina in
            InicioPlaudView(url: pagina.url) { respuesta in
                paginaPlaud = nil
                if let respuesta { Task { await terminar(respuesta) } }
            }
        }
        .confirmationDialog("¿Desconectar Plaud?", isPresented: $confirmarDesconectar, titleVisibility: .visible) {
            Button("Desconectar", role: .destructive) { Task { await desconectar() } }
        } message: {
            Text("El server deja de bajar tus grabaciones nuevas. Las que ya están transcriptas quedan.")
        }
    }

    private func cargar() async {
        do { conectado = try await API(ajustes: ajustes).yo().plaudConectado } catch { self.error = mensajeDe(error) }
    }

    private func empezar() async {
        trabajando = true
        defer { trabajando = false }
        mensaje = nil
        error = nil
        do {
            paginaPlaud = PaginaPlaud(url: try await API(ajustes: ajustes).empezarPlaud())
        } catch {
            self.error = mensajeDe(error)
        }
    }

    private func terminar(_ respuesta: URL) async {
        trabajando = true
        defer { trabajando = false }
        do {
            try await API(ajustes: ajustes).terminarPlaud(respuesta)
            conectado = true
            mensaje = "Listo: Plaud conectado. Tus grabaciones van a empezar a bajar solas."
        } catch {
            self.error = mensajeDe(error)
        }
    }

    private func desconectar() async {
        do {
            try await API(ajustes: ajustes).desconectarPlaud()
            conectado = false
            mensaje = "Plaud desconectado."
        } catch {
            self.error = mensajeDe(error)
        }
    }
}

struct PaginaPlaud: Identifiable {
    let id = UUID()
    let url: URL
}

/// La página de inicio de sesión de Plaud. Al terminar, Plaud manda a http://localhost:8199/auth/callback?code=...
/// (que en el iPhone no existe): la app atrapa esa dirección y se la pasa al server, que es donde espera Plaud.
struct InicioPlaudView: View {
    let url: URL
    let alTerminar: (URL?) -> Void
    @State private var cargando = true
    @State private var pegada = ""
    @State private var mostrarPegar = false

    var body: some View {
        NavigationStack {
            WebPlaud(url: url, cargando: $cargando, alTerminar: alTerminar)
                .ignoresSafeArea(edges: .bottom)
                .overlay { if cargando { ProgressView() } }
                .navigationTitle("Entrar a Plaud")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) {
                        Button("Cancelar") { alTerminar(nil) }
                    }
                    ToolbarItem(placement: .primaryAction) {
                        Menu {
                            Button("Abrir en Safari") { UIApplication.shared.open(url) }
                            Button("Pegar la dirección final") { mostrarPegar = true }
                        } label: {
                            Image(systemName: "ellipsis.circle")
                        }
                    }
                }
                .alert("Pegar la dirección final", isPresented: $mostrarPegar) {
                    TextField("http://localhost:8199/auth/callback?...", text: $pegada)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                    Button("Listo") {
                        if let u = URL(string: pegada.trimmingCharacters(in: .whitespacesAndNewlines)), WebPlaud.esRespuesta(u) {
                            alTerminar(u)
                        }
                    }
                    Button("Cancelar", role: .cancel) {}
                } message: {
                    Text("Si entraste desde Safari, al final queda una página que no carga. Copiá su dirección y pegala acá.")
                }
        }
    }
}

struct WebPlaud: UIViewRepresentable {
    let url: URL
    @Binding var cargando: Bool
    let alTerminar: (URL?) -> Void

    static func esRespuesta(_ url: URL) -> Bool {
        (url.host == "localhost" || url.host == "127.0.0.1") && url.path == "/auth/callback"
    }

    func makeCoordinator() -> Coordinador { Coordinador(self) }

    func makeUIView(context: Context) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent() // sin sesiones viejas de Plaud: entra cada uno con su cuenta
        let web = WKWebView(frame: .zero, configuration: config)
        // Como Safari, para que el inicio con Google o Apple no rechace la página
        web.customUserAgent = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
        web.navigationDelegate = context.coordinator
        web.uiDelegate = context.coordinator
        web.load(URLRequest(url: url))
        return web
    }

    func updateUIView(_ web: WKWebView, context: Context) {}

    final class Coordinador: NSObject, WKNavigationDelegate, WKUIDelegate {
        let padre: WebPlaud
        private var listo = false

        init(_ padre: WebPlaud) { self.padre = padre }

        func webView(_ webView: WKWebView, decidePolicyFor accion: WKNavigationAction,
                     decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
            if let url = accion.request.url, WebPlaud.esRespuesta(url) {
                decisionHandler(.cancel)
                if !listo {
                    listo = true
                    padre.alTerminar(url)
                }
                return
            }
            decisionHandler(.allow)
        }

        // Ventanas nuevas (por ejemplo "Entrar con Google") se abren en la misma vista
        func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                     for accion: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
            if accion.targetFrame == nil { webView.load(accion.request) }
            return nil
        }

        func webView(_ webView: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
            padre.cargando = true
        }

        func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
            padre.cargando = false
        }

        func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
            padre.cargando = false
        }

        func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
            padre.cargando = false
        }
    }
}
