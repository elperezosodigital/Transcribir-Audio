import SwiftUI

@main
struct TranscribirAudioApp: App {
    @State private var ajustes = Ajustes()

    var body: some Scene {
        WindowGroup {
            ListaView()
                .environment(ajustes)
                // Un audio compartido desde WhatsApp, Mail o Archivos ("Abrir con Transcribir")
                .onOpenURL { url in
                    if url.isFileURL { Navegacion.shared.archivosEntrantes.append(url) }
                }
        }
    }
}
