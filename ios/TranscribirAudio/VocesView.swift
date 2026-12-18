import SwiftUI

/// Las personas cuya voz el server ya reconoce sola. Se aprenden al ponerle nombre a una voz en una reunión.
struct VocesView: View {
    @Environment(Ajustes.self) private var ajustes
    @State private var voces: [VozConocida] = []
    @State private var cargando = true
    @State private var error: String?

    var body: some View {
        List {
            if let error { Text(error).font(.footnote).foregroundStyle(.orange) }
            Section {
                ForEach(voces) { v in
                    LabeledContent(v.nombre, value: v.muestras == 1 ? "1 reunión" : "\(v.muestras) reuniones")
                }
                .onDelete { indices in
                    let nombres = indices.map { voces[$0].nombre }
                    voces.remove(atOffsets: indices)
                    Task {
                        for n in nombres { try? await API(ajustes: ajustes).olvidarVoz(n) }
                    }
                }
            } footer: {
                Text("Cuando le ponés nombre a una voz en una reunión (por ejemplo la tuya), el server la recuerda y en las grabaciones siguientes la reconoce solo. Cuantas más reuniones, mejor la reconoce. Deslizá para que olvide una voz.")
            }
        }
        .overlay {
            if voces.isEmpty && !cargando {
                ContentUnavailableView("Ninguna voz todavía", systemImage: "person.wave.2",
                                       description: Text("Abrí una reunión, tocá Nombres de las personas y poné tu nombre en tu voz."))
            }
        }
        .navigationTitle("Voces conocidas")
        .navigationBarTitleDisplayMode(.inline)
        .task {
            defer { cargando = false }
            do { voces = try await API(ajustes: ajustes).voces() } catch { self.error = error.localizedDescription }
        }
    }
}
