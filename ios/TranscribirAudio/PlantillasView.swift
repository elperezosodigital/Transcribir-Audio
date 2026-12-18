import SwiftUI

/// Elegir con qué plantilla se arma el resumen. Rehace el resumen y el mapa mental sin volver a transcribir.
struct PlantillasView: View {
    let reunion: Reunion
    var alTerminar: () async -> Void

    @Environment(Ajustes.self) private var ajustes
    @Environment(\.dismiss) private var cerrar
    @State private var plantillas: [Plantilla] = []
    @State private var elegida = "reunion"
    @State private var instrucciones = ""
    @State private var guardando = false
    @State private var error: String?

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    if plantillas.isEmpty && error == nil { ProgressView() }
                    ForEach(plantillas) { p in
                        Button {
                            elegida = p.id
                        } label: {
                            HStack {
                                VStack(alignment: .leading, spacing: 2) {
                                    Text(p.nombre).foregroundStyle(.primary)
                                    Text(p.descripcion).font(.caption).foregroundStyle(.secondary)
                                }
                                Spacer()
                                if elegida == p.id { Image(systemName: "checkmark").foregroundStyle(Color.accentColor) }
                            }
                        }
                    }
                } footer: {
                    Text("Se vuelve a hacer el resumen y el mapa mental con la IA del server. Puede tardar unos minutos.")
                }

                if elegida == "personalizada" {
                    Section("¿Qué querés que saque?") {
                        TextField("Ej.: lista de materiales con cantidades y un presupuesto estimado por ambiente",
                                  text: $instrucciones, axis: .vertical)
                            .lineLimit(3 ... 8)
                    }
                }

                if let error {
                    Section { Text(error).foregroundStyle(.orange) }
                }
            }
            .navigationTitle("Plantilla del resumen")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancelar") { cerrar() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Rehacer") { Task { await rehacer() } }
                        .disabled(guardando || plantillas.isEmpty
                            || (elegida == "personalizada" && instrucciones.trimmingCharacters(in: .whitespaces).isEmpty))
                }
            }
            .task {
                elegida = reunion.plantilla ?? "reunion"
                instrucciones = reunion.instrucciones ?? ""
                do { plantillas = try await API(ajustes: ajustes).plantillas() } catch { self.error = error.localizedDescription }
            }
        }
    }

    private func rehacer() async {
        guardando = true
        defer { guardando = false }
        do {
            try await API(ajustes: ajustes).rehacerResumen(
                reunion.id, plantilla: elegida, instrucciones: elegida == "personalizada" ? instrucciones : nil)
            await alTerminar()
            cerrar()
        } catch { self.error = error.localizedDescription }
    }
}
