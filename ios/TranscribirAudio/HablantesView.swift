import SwiftUI

/// Ponerle nombre a cada voz ("Persona 1" → "Kamal") y, si no separó bien, decir cuántas personas hablan.
struct HablantesView: View {
    let reunion: Reunion
    var alTerminar: () async -> Void

    @Environment(Ajustes.self) private var ajustes
    @Environment(\.dismiss) private var cerrar
    @State private var nombres: [Int: String] = [:]
    @State private var personas = 2
    @State private var guardando = false
    @State private var error: String?

    var body: some View {
        NavigationStack {
            Form {
                if reunion.listaHablantes.isEmpty {
                    Section {
                        Text("Esta reunión se transcribió sin separar las voces. Volvé a transcribirla para que diga quién habla.")
                            .foregroundStyle(.secondary)
                    }
                } else {
                    Section {
                        ForEach(reunion.listaHablantes, id: \.self) { h in
                            HStack(alignment: .top) {
                                Circle().fill(ColoresHablantes.color(h)).frame(width: 12, height: 12).padding(.top, 5)
                                VStack(alignment: .leading, spacing: 4) {
                                    TextField("Persona \(h + 1)", text: Binding(
                                        get: { nombres[h] ?? "" },
                                        set: { nombres[h] = $0 }
                                    ))
                                    .textInputAutocapitalization(.words)
                                    if let frase = primeraFrase(de: h) {
                                        Text("“\(frase)”").font(.caption).foregroundStyle(.secondary).lineLimit(2)
                                    }
                                }
                            }
                        }
                    } header: {
                        Text("¿Quién es quién?")
                    } footer: {
                        Text("El resumen, el mapa mental y los archivos que exportes van a usar estos nombres.")
                    }
                }

                Section {
                    Stepper("Hablan \(personas) personas", value: $personas, in: 1 ... 10)
                    Button("Volver a separar las voces") { Task { await reseparar() } }
                        .disabled(guardando)
                } header: {
                    Text("¿Separó mal las voces?")
                } footer: {
                    Text("Vuelve a transcribir la reunión diciéndole cuántas personas hablan. Tarda lo mismo que la primera vez y se pierden los nombres que hayas puesto.")
                }

                if let error {
                    Section { Text(error).foregroundStyle(.orange) }
                }
            }
            .navigationTitle("Personas")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancelar") { cerrar() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Guardar") { Task { await guardar() } }
                        .disabled(guardando || reunion.listaHablantes.isEmpty)
                }
            }
            .onAppear {
                for h in reunion.listaHablantes {
                    if let n = reunion.hablantes?[String(h)] { nombres[h] = n }
                }
                personas = reunion.personas ?? max(reunion.listaHablantes.count, 2)
            }
        }
    }

    /// Una frase larga de esa persona, para reconocer la voz.
    private func primeraFrase(de h: Int) -> String? {
        reunion.segmentos.first { $0.hablante == h && $0.texto.count > 25 }?.texto
            ?? reunion.segmentos.first { $0.hablante == h }?.texto
    }

    private func guardar() async {
        guardando = true
        defer { guardando = false }
        var cambios: [String: String] = [:]
        for h in reunion.listaHablantes {
            let nuevo = (nombres[h] ?? "").trimmingCharacters(in: .whitespaces)
            if nuevo != (reunion.hablantes?[String(h)] ?? "") { cambios[String(h)] = nuevo }
        }
        do {
            if !cambios.isEmpty { try await API(ajustes: ajustes).nombrarHablantes(reunion.id, nombres: cambios) }
            await alTerminar()
            cerrar()
        } catch { self.error = error.localizedDescription }
    }

    private func reseparar() async {
        guardando = true
        defer { guardando = false }
        do {
            try await API(ajustes: ajustes).reprocesar(reunion.id, personas: personas)
            await alTerminar()
            cerrar()
        } catch { self.error = error.localizedDescription }
    }
}
