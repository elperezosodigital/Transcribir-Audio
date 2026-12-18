import SwiftUI

/// Palabras que el server tiene que escribir bien (nombres, marcas, materiales) y correcciones automáticas.
struct VocabularioView: View {
    @Environment(Ajustes.self) private var ajustes
    @State private var palabras = ""
    @State private var reemplazos: [Reemplazo] = []
    @State private var de = ""
    @State private var a = ""
    @State private var cargado = false
    @State private var mensaje: String?

    var body: some View {
        Form {
            Section {
                TextField("Una palabra o nombre por línea", text: $palabras, axis: .vertical)
                    .lineLimit(4 ... 12)
                    .autocorrectionDisabled()
            } header: {
                Text("Palabras propias")
            } footer: {
                Text("Nombres de clientes, marcas, materiales y términos de obra. El server los usa como pista al transcribir las grabaciones nuevas. Entran unas 60 palabras; las de cada cliente se cargan en su ficha.")
            }

            Section {
                ForEach(reemplazos) { r in
                    HStack {
                        Text(r.de).foregroundStyle(.secondary)
                        Image(systemName: "arrow.right").font(.caption).foregroundStyle(.secondary)
                        Text(r.a.isEmpty ? "(borrar)" : r.a)
                    }
                }
                .onDelete { reemplazos.remove(atOffsets: $0) }
                HStack {
                    TextField("Cuando escriba…", text: $de).autocorrectionDisabled().textInputAutocapitalization(.never)
                    Image(systemName: "arrow.right").font(.caption).foregroundStyle(.secondary)
                    TextField("poné…", text: $a).autocorrectionDisabled()
                    Button { agregar() } label: { Image(systemName: "plus.circle.fill") }
                        .buttonStyle(.borderless)
                        .disabled(de.trimmingCharacters(in: .whitespaces).isEmpty)
                }
            } header: {
                Text("Correcciones automáticas")
            } footer: {
                Text("Se aplican solas a cada grabación nueva. Para corregir una reunión que ya está, usá \"Corregir una palabra\" en su menú.")
            }

            if let mensaje { Section { Text(mensaje).font(.footnote) } }
        }
        .navigationTitle("Vocabulario")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .confirmationAction) {
                Button("Guardar") { Task { await guardar() } }.disabled(!cargado)
            }
        }
        .task { await cargar() }
    }

    private func agregar() {
        let nuevo = Reemplazo(de: de.trimmingCharacters(in: .whitespaces), a: a.trimmingCharacters(in: .whitespaces))
        reemplazos.removeAll { $0.de.lowercased() == nuevo.de.lowercased() }
        reemplazos.append(nuevo)
        de = ""
        a = ""
    }

    private func cargar() async {
        do {
            let v = try await API(ajustes: ajustes).vocabulario()
            palabras = v.palabras
            reemplazos = v.reemplazos
            cargado = true
        } catch { mensaje = error.localizedDescription }
    }

    private func guardar() async {
        if !de.trimmingCharacters(in: .whitespaces).isEmpty { agregar() }
        do {
            let v = try await API(ajustes: ajustes).guardarVocabulario(VocabularioUsuario(palabras: palabras, reemplazos: reemplazos))
            palabras = v.palabras
            reemplazos = v.reemplazos
            mensaje = "Guardado. Se usa desde la próxima grabación."
        } catch { mensaje = error.localizedDescription }
    }
}
