import AppIntents
import Observation
import SwiftUI

/// Pedidos que llegan de afuera de la app: el atajo "Grabar reunión" (Siri, Atajos, botón de acción)
/// o un audio abierto desde WhatsApp, Mail o Archivos con "Compartir".
@MainActor
@Observable
final class Navegacion {
    static let shared = Navegacion()
    /// El atajo pidió abrir la grabadora y empezar a grabar ya
    var grabarAhora = false
    /// Audios que se abrieron con la app y hay que subir
    var archivosEntrantes: [URL] = []
}

/// "Oye Siri, grabar reunión en Transcribir". También aparece en Atajos y se puede poner en el botón
/// de acción del iPhone, para empezar a grabar sin buscar la app.
struct GrabarReunionIntent: AppIntent {
    static var title: LocalizedStringResource = "Grabar reunión"
    static var description = IntentDescription("Abre la grabadora y empieza a grabar enseguida.")
    static var openAppWhenRun: Bool = true

    @MainActor
    func perform() async throws -> some IntentResult {
        Navegacion.shared.grabarAhora = true
        return .result()
    }
}

struct AtajosDeLaApp: AppShortcutsProvider {
    static var appShortcuts: [AppShortcut] {
        AppShortcut(
            intent: GrabarReunionIntent(),
            phrases: ["Grabar reunión en \(.applicationName)", "Grabar con \(.applicationName)",
                      "Empezar a grabar en \(.applicationName)"],
            shortTitle: "Grabar reunión",
            systemImageName: "mic.fill"
        )
    }
}
