import SwiftUI

/// Resultados de buscar en todas las grabaciones: en qué reunión y en qué minuto se dijo.
struct BusquedaView: View {
    let resultados: [ResultadoBusqueda]
    let buscando: Bool

    var body: some View {
        List {
            ForEach(resultados) { r in
                Section {
                    if r.coincidencias.isEmpty {
                        NavigationLink {
                            DetalleView(id: r.id, tituloInicial: r.titulo)
                        } label: {
                            Text(r.enTitulo ? "Aparece en el título" : "Aparece en el resumen o en tus notas")
                                .font(.subheadline).foregroundStyle(.secondary)
                        }
                    }
                    ForEach(r.coincidencias) { c in
                        NavigationLink {
                            DetalleView(id: r.id, tituloInicial: r.titulo, saltarA: c.inicio)
                        } label: {
                            HStack(alignment: .firstTextBaseline, spacing: 10) {
                                Text(Formato.marca(c.inicio)).font(.caption.monospacedDigit()).foregroundStyle(Color.accentColor)
                                VStack(alignment: .leading, spacing: 2) {
                                    if let quien = c.quien { Text(quien).font(.caption.bold()).foregroundStyle(.secondary) }
                                    Text(c.texto).font(.subheadline).lineLimit(3)
                                }
                            }
                        }
                    }
                    if r.veces > r.coincidencias.count {
                        Text("y \(r.veces - r.coincidencias.count) veces más").font(.caption).foregroundStyle(.secondary)
                    }
                } header: {
                    HStack {
                        Text(r.titulo).textCase(nil)
                        Spacer()
                        Text(Formato.fechaLegible(r.grabadaEn)).textCase(nil)
                    }
                }
            }
        }
        .listStyle(.insetGrouped)
        .overlay {
            if resultados.isEmpty {
                if buscando { ProgressView() } else {
                    ContentUnavailableView("Sin resultados", systemImage: "magnifyingglass",
                                           description: Text("No se dijo eso en ninguna grabación."))
                }
            }
        }
    }
}
