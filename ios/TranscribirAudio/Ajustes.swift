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

    var configurado: Bool { !direccion.isEmpty && !token.isEmpty }

    init() {
        direccion = UserDefaults.standard.string(forKey: "direccion") ?? ""
        usuario = UserDefaults.standard.string(forKey: "usuario") ?? ""
        nombre = UserDefaults.standard.string(forKey: "nombre") ?? ""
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

    var body: some View {
        Form {
            Section {
                TextField("https://mi-server.ts.net", text: $direccion)
                    .keyboardType(.URL)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
            } header: {
                Text("Server")
            } footer: {
                Text("La dirección que te da Tailscale para el server del equipo.")
            }

            Section("Tu cuenta") {
                TextField("Usuario", text: $usuario)
                    .textContentType(.username)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                SecureField("Contraseña", text: $contrasena)
                    .textContentType(.password)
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

    private func entrar() async {
        var d = direccion.trimmingCharacters(in: .whitespacesAndNewlines)
        if !d.contains("://") { d = "https://" + d }
        while d.hasSuffix("/") { d.removeLast() }
        entrando = true
        defer { entrando = false }
        do {
            let sesion = try await API.iniciarSesion(direccion: d, usuario: usuario.trimmingCharacters(in: .whitespaces),
                                                     contrasena: contrasena)
            ajustes.direccion = d
            ajustes.usuario = sesion.usuario
            ajustes.nombre = sesion.nombre
            ajustes.token = sesion.token
            contrasena = ""
            cerrar()
        } catch {
            self.error = error.localizedDescription
        }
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

            Section("Server") {
                if let estado {
                    LabeledContent("Plaud", value: estado.plaudConectado == true ? "Conectado" : "Sin conectar")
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
                SecureField("Contraseña actual", text: $actual)
                SecureField("Contraseña nueva (mínimo 8)", text: $nueva)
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
        .task { await cargar() }
    }

    private func cargar() async {
        do { estado = try await API(ajustes: ajustes).estado() } catch {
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
