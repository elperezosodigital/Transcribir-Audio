import SwiftUI

/// Unir varias grabaciones en una sola (por ejemplo una visita que quedó partida en dos audios).
/// Se unen en el orden en que las tocás; las originales no se tocan.
struct UnirView: View {
    let reuniones: [ResumenReunion]

    @Environment(Ajustes.self) private var ajustes
    @Environment(\.dismiss) private var cerrar
    @State private var elegidas: [Int] = []
    @State private var titulo = ""
    @State private var uniendo = false
    @State private var error: String?

    var body: some View {
        NavigationStack {
            List {
                Section {
                    TextField("Título de la grabación unida (opcional)", text: $titulo)
                } footer: {
                    Text("Tocá las grabaciones en el orden en que tienen que ir. El server crea una nueva y la vuelve a transcribir; las originales quedan como están.")
                }
                if let error { Section { Text(error).foregroundStyle(.orange) } }
                Section {
                    ForEach(reuniones) { r in
                        Button { alternar(r.id) } label: {
                            HStack {
                                if let orden = elegidas.firstIndex(of: r.id) {
                                    Text("\(orden + 1)").font(.headline).frame(width: 28, height: 28)
                                        .background(Color.accentColor, in: Circle()).foregroundStyle(.white)
                                } else {
                                    Image(systemName: "circle").font(.title2).foregroundStyle(.secondary).frame(width: 28)
                                }
                                FilaReunion(reunion: r)
                            }
                        }
                        .buttonStyle(.plain)
                    }
                }
            }
            .navigationTitle("Unir grabaciones")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancelar") { cerrar() } }
                ToolbarItem(placement: .confirmationAction) {
                    if uniendo { ProgressView() } else {
                        Button("Unir \(elegidas.count)") { Task { await unir() } }.disabled(elegidas.count < 2)
                    }
                }
            }
        }
    }

    private func alternar(_ id: Int) {
        if let i = elegidas.firstIndex(of: id) { elegidas.remove(at: i) } else if elegidas.count < 10 { elegidas.append(id) }
    }

    private func unir() async {
        uniendo = true
        defer { uniendo = false }
        do {
            _ = try await API(ajustes: ajustes).unir(elegidas, titulo: titulo)
            cerrar()
        } catch { self.error = error.localizedDescription }
    }
}
