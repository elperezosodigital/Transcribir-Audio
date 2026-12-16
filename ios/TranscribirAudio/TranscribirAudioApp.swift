import SwiftUI

@main
struct TranscribirAudioApp: App {
    @State private var ajustes = Ajustes()

    var body: some Scene {
        WindowGroup {
            ListaView()
                .environment(ajustes)
        }
    }
}
