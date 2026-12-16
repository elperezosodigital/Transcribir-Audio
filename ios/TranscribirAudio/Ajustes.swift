import Foundation
import Observation
import Security
import SwiftUI

/// Dirección del server (en UserDefaults) y clave (en el llavero del iPhone).
@Observable
final class Ajustes {
    var direccion: String {
        didSet { UserDefaults.standard.set(direccion, forKey: "direccion") }
    }

    var clave: String {
        didSet { Llavero.guardar(clave, cuenta: "clave_api") }
    }

    var configurado: Bool { !direccion.isEmpty && !clave.isEmpty }

    init() {
        direccion = UserDefaults.standard.string(forKey: "direccion") ?? ""
        clave = Llavero.leer(cuenta: "clave_api") ?? ""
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

struct AjustesView: View {
    @Environment(Ajustes.self) private var ajustes
    @Environment(\.dismiss) private var cerrar
    @State private var direccion = ""
    @State private var clave = ""
    @State private var probando = false
    @State private var resultado: String?

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextField("https://mi-server.ts.net", text: $direccion)
                        .keyboardType(.URL)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                    SecureField("Clave (CLAVE_API del archivo .env)", text: $clave)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                } header: {
                    Text("Server")
                } footer: {
                    Text("La dirección es la que te da Tailscale (o tu túnel de Cloudflare). La clave es la misma que pusiste en el archivo .env del server.")
                }

                Section {
                    Button {
                        Task { await probar() }
                    } label: {
                        HStack {
                            Text("Probar conexión")
                            if probando { Spacer(); ProgressView() }
                        }
                    }
                    if let resultado { Text(resultado).font(.footnote) }
                }
            }
            .navigationTitle("Ajustes")
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Guardar") {
                        guardar()
                        cerrar()
                    }
                    .disabled(direccion.isEmpty || clave.isEmpty)
                }
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancelar") { cerrar() }
                }
            }
            .onAppear {
                direccion = ajustes.direccion
                clave = ajustes.clave
            }
        }
    }

    private func guardar() {
        var d = direccion.trimmingCharacters(in: .whitespacesAndNewlines)
        if !d.isEmpty, !d.contains("://") { d = "https://" + d }
        ajustes.direccion = d
        ajustes.clave = clave.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private func probar() async {
        guardar()
        probando = true
        defer { probando = false }
        do {
            let estado = try await API(ajustes: ajustes).estado()
            resultado = "Conectado. Pendientes en el server: \(estado.pendientes)."
                + (estado.ultimoError.map { "\nAviso del server: \($0)" } ?? "")
        } catch {
            resultado = "No conecta: \(error.localizedDescription)"
        }
    }
}
