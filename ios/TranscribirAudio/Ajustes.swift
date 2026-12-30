import Foundation
import Observation
import Security
import SwiftUI

/// Dirección del server y usuario (en UserDefaults) y token de sesión (en el llavero del iPhone).
@Observable
final class Ajustes {
    var direccion: String {
        didSet { UserDefaults.standard.set(direccion, forKey: "direccion") }
    }

    var usuario: String {
        didSet { UserDefaults.standard.set(usuario, forKey: "usuario") }
    }

    var nombre: String {
        didSet { UserDefaults.standard.set(nombre, forKey: "nombre") }
    }

    var token: String {
        didSet { Llavero.guardar(token, cuenta: "token_sesion") }
    }

    var esAdmin: Bool {
        didSet { UserDefaults.standard.set(esAdmin, forKey: "es_admin") }
    }

    var configurado: Bool { !direccion.isEmpty && !token.isEmpty }

    init() {
        // La app trae la dirección del server: reemplaza la de Tailscale que hubiera guardada, sin cerrar la sesión.
        direccion = Conexion.direccion ?? UserDefaults.standard.string(forKey: "direccion") ?? ""
        usuario = UserDefaults.standard.string(forKey: "usuario") ?? ""
        nombre = UserDefaults.standard.string(forKey: "nombre") ?? ""
        esAdmin = UserDefaults.standard.bool(forKey: "es_admin")
        token = Llavero.leer(cuenta: "token_sesion") ?? ""
        Llavero.guardar("", cuenta: "clave_api") // borra la clave de la versión anterior de la app
    }

    func olvidarSesion() {
        token = ""
    }
}

enum Llavero {
    private static let servicio = "TranscribirAudio"

    static func guardar(_ valor: String, cuenta: String) {
        let consulta: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: servicio,
            kSecAttrAccount as String: cuenta,
        ]
        SecItemDelete(consulta as CFDictionary)
        guard !valor.isEmpty else { return }
        var nuevo = consulta
        nuevo[kSecValueData as String] = Data(valor.utf8)
        nuevo[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlock
        SecItemAdd(nuevo as CFDictionary, nil)
    }

    static func leer(cuenta: String) -> String? {
        let consulta: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: servicio,
            kSecAttrAccount as String: cuenta,
            kSecReturnData as String: true,
            kSecMatchLimit as String: kSecMatchLimitOne,
        ]
        var resultado: AnyObject?
        guard SecItemCopyMatching(consulta as CFDictionary, &resultado) == errSecSuccess,
              let datos = resultado as? Data
        else { return nil }
        return String(data: datos, encoding: .utf8)
    }
}

/// Inicio de sesión (si no hay sesión) o datos de la cuenta (si ya hay).
struct AjustesView: View {
    @Environment(Ajustes.self) private var ajustes
    @Environment(\.dismiss) private var cerrar

    var body: some View {
        NavigationStack {
            Group {
                if ajustes.configurado { CuentaView() } else { InicioSesionView() }
            }
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cerrar") { cerrar() }
                }
            }
        }
    }
}

struct InicioSesionView: View {
    @Environment(Ajustes.self) private var ajustes
    @Environment(\.dismiss) private var cerrar
    @State private var direccion = ""
    @State private var usuario = ""
    @State private var contrasena = ""
    @State private var entrando = false
    @State private var error: String?
    /// Sesión recién iniciada con una contraseña que puso el administrador: falta elegir una propia.
    @State private var sesionTemporal: SesionIniciada?
    @State private var nueva = ""
    @State private var repetida = ""

    var body: some View {
        if let sesionTemporal { elegirContrasena(sesionTemporal) } else { formulario }
    }

    private func elegirContrasena(_ sesion: SesionIniciada) -> some View {
        Form {
            Section {
                Text("Hola, \(sesion.nombre). Tu contraseña la puso el administrador: elegí una propia para seguir.")
            }
            Section("Contraseña nueva") {
                CampoContrasena(titulo: "Mínimo 8 caracteres", texto: $nueva, tipo: .newPassword)
                CampoContrasena(titulo: "Repetila", texto: $repetida, tipo: .newPassword)
            }
            Section {
                Button {
                    Task { await guardarContrasena(sesion) }
                } label: {
                    HStack {
                        Text("Guardar y entrar")
                        if entrando { Spacer(); ProgressView() }
                    }
                }
                .disabled(nueva.count < 8 || nueva != repetida || nueva == contrasena || entrando)
                if !repetida.isEmpty && nueva != repetida {
                    Text("No coinciden.").font(.footnote).foregroundStyle(.orange)
                } else if !nueva.isEmpty && nueva == contrasena {
                    Text("Tiene que ser distinta a la que te dieron.").font(.footnote).foregroundStyle(.orange)
                }
                if let error { Text(error).font(.footnote).foregroundStyle(.red) }
            }
        }
        .navigationTitle("Tu contraseña")
    }

    private var formulario: some View {
        Form {
            if Conexion.direccion == nil {
                Section("Server") {
                    TextField("https://mi-server.com", text: $direccion)
                        .keyboardType(.URL)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                }
            }

            Section("Tu cuenta") {
                TextField("Usuario", text: $usuario)
                    .textContentType(.username)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                CampoContrasena(titulo: "Contraseña", texto: $contrasena)
            }

            Section {
                Button {
                    Task { await entrar() }
                } label: {
                    HStack {
                        Text("Iniciar sesión")
                        if entrando { Spacer(); ProgressView() }
                    }
                }
                .disabled(direccion.isEmpty || usuario.isEmpty || contrasena.isEmpty || entrando)
                if let error { Text(error).font(.footnote).foregroundStyle(.red) }
            } footer: {
                Text("Si no tenés usuario, pedile al administrador que te cree uno en el server.")
            }
        }
        .navigationTitle("Iniciar sesión")
        .onAppear {
            direccion = ajustes.direccion
            usuario = ajustes.usuario
        }
    }

    private var direccionLimpia: String {
        var d = direccion.trimmingCharacters(in: .whitespacesAndNewlines)
        if !d.contains("://") { d = "https://" + d }
        while d.hasSuffix("/") { d.removeLast() }
        return d
    }

    private func entrar() async {
        let d = direccionLimpia
        entrando = true
        defer { entrando = false }
        do {
            let sesion = try await API.iniciarSesion(direccion: d, usuario: usuario.trimmingCharacters(in: .whitespaces),
                                                     contrasena: contrasena)
            error = nil
            if sesion.cambiarContrasena == true {
                sesionTemporal = sesion
            } else {
                guardar(sesion, direccion: d)
            }
        } catch {
            self.error = error.localizedDescription
        }
    }

    private func guardarContrasena(_ sesion: SesionIniciada) async {
        let d = direccionLimpia
        guard let base = API.url(d) else { return }
        entrando = true
        defer { entrando = false }
        do {
            // Al cambiar la contraseña el server cierra las sesiones: se vuelve a entrar con la nueva
            try await API(base: base, token: sesion.token).cambiarContrasena(actual: contrasena, nueva: nueva)
            let nuevaSesion = try await API.iniciarSesion(direccion: d, usuario: sesion.usuario, contrasena: nueva)
            guardar(nuevaSesion, direccion: d)
        } catch {
            self.error = error.localizedDescription
        }
    }

    private func guardar(_ sesion: SesionIniciada, direccion d: String) {
        ajustes.direccion = d
        ajustes.usuario = sesion.usuario
        ajustes.nombre = sesion.nombre
        ajustes.esAdmin = sesion.esAdmin ?? false
        ajustes.token = sesion.token
        contrasena = ""
        nueva = ""
        repetida = ""
        cerrar()
    }
}

struct CuentaView: View {
    @Environment(Ajustes.self) private var ajustes
    @State private var estado: EstadoServidor?
    @State private var error: String?
    @State private var actual = ""
    @State private var nueva = ""
    @State private var mensaje: String?

    var body: some View {
        Form {
            Section("Cuenta") {
                LabeledContent("Nombre", value: ajustes.nombre)
                LabeledContent("Usuario", value: ajustes.usuario)
                LabeledContent("Server", value: ajustes.direccion)
            }

            Section {
                NavigationLink { PlaudView() } label: {
                    LabeledContent {
                        Text(estado.map { $0.plaudConectado == true ? "Conectado" : "Sin conectar" } ?? "")
                    } label: {
                        Label("Mi Plaud", systemImage: "waveform.circle")
                    }
                }
                if ajustes.esAdmin {
                    NavigationLink { UsuariosView() } label: { Label("Usuarios del equipo", systemImage: "person.2") }
                }
            } footer: {
                Text("Cada persona conecta su propia cuenta de Plaud desde su sesión en la app.")
            }

            Section("Server") {
                if let estado {
                    LabeledContent("En cola", value: "\(estado.pendientes)")
                    if let e = estado.ultimoError { Text(e).font(.footnote).foregroundStyle(.orange) }
                } else if let error {
                    Text(error).font(.footnote).foregroundStyle(.red)
                } else {
                    ProgressView()
                }
            }

            Section {
                NavigationLink { VocabularioView() } label: { Label("Vocabulario y correcciones", systemImage: "textformat.abc") }
                NavigationLink { VocesView() } label: { Label("Voces conocidas", systemImage: "person.wave.2") }
            } footer: {
                Text("Nombres, marcas y materiales que el server tiene que escribir bien, y las voces que ya reconoce solo.")
            }

            Section {
                CampoContrasena(titulo: "Contraseña actual", texto: $actual)
                CampoContrasena(titulo: "Contraseña nueva (mínimo 8)", texto: $nueva, tipo: .newPassword)
                Button("Cambiar contraseña") { Task { await cambiar() } }
                    .disabled(actual.isEmpty || nueva.count < 8)
                if let mensaje { Text(mensaje).font(.footnote) }
            } header: {
                Text("Contraseña")
            }

            SeccionVersion()

            Section {
                Button("Cerrar sesión", role: .destructive) { Task { await salir() } }
            }
        }
        .navigationTitle("Cuenta")
        .onAppear { Task { await cargar() } }  // también al volver de Mi Plaud
    }

    private func cargar() async {
        do {
            let api = try API(ajustes: ajustes)
            estado = try await api.estado()
            if let yo = try? await api.yo() { ajustes.esAdmin = yo.esAdmin }
        } catch {
            if case ErrorAPI.sesionVencida = error { ajustes.olvidarSesion() }
            self.error = error.localizedDescription
        }
    }

    private func cambiar() async {
        do {
            try await API(ajustes: ajustes).cambiarContrasena(actual: actual, nueva: nueva)
            // El server cierra todas las sesiones al cambiar la contraseña
            mensaje = "Contraseña cambiada. Volvé a iniciar sesión con la nueva."
            actual = ""
            nueva = ""
            ajustes.olvidarSesion()
        } catch {
            mensaje = error.localizedDescription
        }
    }

    private func salir() async {
        try? await API(ajustes: ajustes).cerrarSesion()
        ajustes.olvidarSesion()
    }
}
