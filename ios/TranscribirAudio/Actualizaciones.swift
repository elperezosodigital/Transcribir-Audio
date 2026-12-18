import SwiftUI

/// Versión del server y la última versión de la app que tiene el server (la que se sube a TestFlight).
struct VersionServidor: Decodable {
    let commit: String?
    let fecha: String?
    let ultimaRevision: String?
    let actualizadoEn: String?
    let ultimoError: String?
    let actualizaSolo: Bool?
    let minutosActualizar: Double?
    let appVersion: String?
    let appBuild: Int?

    enum CodingKeys: String, CodingKey {
        case commit, fecha
        case ultimaRevision = "ultima_revision"
        case actualizadoEn = "actualizado_en"
        case ultimoError = "ultimo_error"
        case actualizaSolo = "actualiza_solo"
        case minutosActualizar = "minutos_actualizar"
        case appVersion = "app_version"
        case appBuild = "app_build"
    }

    /// Hay una versión de la app más nueva que la instalada en este iPhone.
    var hayAppNueva: Bool {
        guard let appBuild else { return false }
        return appBuild > VersionApp.build
    }
}

enum VersionApp {
    static var version: String { Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "?" }
    static var build: Int { Int(Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String ?? "") ?? 0 }
    static var texto: String { "\(version) (\(build))" }

    /// Abre TestFlight, donde se instala la versión nueva.
    static func abrirTestFlight() {
        let testflight = URL(string: "itms-beta://")!
        let tienda = URL(string: "https://apps.apple.com/app/testflight/id899247664")!
        UIApplication.shared.open(testflight) { abrio in
            if !abrio { UIApplication.shared.open(tienda) }
        }
    }
}

extension API {
    func version() async throws -> VersionServidor {
        try await json(pedido("api/version"))
    }

    /// Pide al server que busque cambios en GitHub ahora, sin esperar la revisión de cada 5 minutos.
    func actualizarServer() async throws {
        _ = try await enviar(pedido("api/actualizar", metodo: "POST"))
    }
}

/// Aviso arriba de la lista cuando hay una versión nueva de la app.
struct AvisoAppNueva: View {
    let version: VersionServidor

    var body: some View {
        HStack {
            Label("Hay una versión nueva de la app (\(version.appVersion ?? "") - \(version.appBuild ?? 0))",
                  systemImage: "arrow.down.app")
                .font(.footnote)
            Spacer()
            Button("Actualizar") { VersionApp.abrirTestFlight() }
                .buttonStyle(.borderedProminent)
                .font(.footnote)
        }
    }
}

/// Sección de Ajustes: versión de la app y del server, y botones para actualizar.
struct SeccionVersion: View {
    @Environment(Ajustes.self) private var ajustes
    @State private var version: VersionServidor?
    @State private var mensaje: String?
    @State private var pidiendo = false

    var body: some View {
        Section {
            LabeledContent("App", value: VersionApp.texto)
            if let v = version {
                LabeledContent("Server", value: [v.commit ?? "", Formato.fechaLegible(v.fecha)].filter { !$0.isEmpty }.joined(separator: " · "))
                if v.actualizaSolo == true {
                    LabeledContent("Buscó cambios", value: v.ultimaRevision.map { Formato.fechaLegible($0) } ?? "Todavía no")
                }
                if let e = v.ultimoError { Text(e).font(.footnote).foregroundStyle(.orange) }
            }
            Button {
                VersionApp.abrirTestFlight()
            } label: {
                Label(version?.hayAppNueva == true ? "Instalar la versión nueva de la app" : "Buscar actualización de la app",
                      systemImage: "arrow.down.app")
            }
            Button {
                Task { await actualizarServer() }
            } label: {
                HStack {
                    Label("Actualizar el server ahora", systemImage: "arrow.triangle.2.circlepath")
                    if pidiendo { Spacer(); ProgressView() }
                }
            }
            .disabled(pidiendo)
            if let mensaje { Text(mensaje).font(.footnote) }
        } header: {
            Text("Versión")
        } footer: {
            if version?.actualizaSolo == true {
                Text("El server busca cambios en GitHub cada \(Int(version?.minutosActualizar ?? 5)) minutos y se actualiza solo cuando no está transcribiendo. La app se actualiza desde TestFlight.")
            } else {
                Text("La app se actualiza desde TestFlight.")
            }
        }
        .task { await cargar() }
    }

    private func cargar() async {
        version = try? await API(ajustes: ajustes).version()
    }

    private func actualizarServer() async {
        pidiendo = true
        defer { pidiendo = false }
        do {
            try await API(ajustes: ajustes).actualizarServer()
            mensaje = "Listo: el server busca cambios ahora. Si hay, se reinicia solo en un minuto (o cuando termine lo que está transcribiendo)."
            try? await Task.sleep(for: .seconds(20))
            await cargar()
        } catch {
            mensaje = error.localizedDescription
        }
    }
}
