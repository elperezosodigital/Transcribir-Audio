import SwiftUI

/// Las tareas de todas las reuniones en una sola lista, para tildarlas a medida que se hacen.
struct PendientesView: View {
    @Environment(Ajustes.self) private var ajustes
    @State private var tareas: [Punto] = []
    @State private var verHechas = false
    @State private var cargando = true
    @State private var error: String?

    /// Agrupadas por reunión, en el orden en que llegan (primero las que tienen fecha más cercana)
    private var grupos: [(id: Int, titulo: String, tareas: [Punto])] {
        var orden: [Int] = []
        var porReunion: [Int: [Punto]] = [:]
        for t in tareas {
            if porReunion[t.reunionId] == nil { orden.append(t.reunionId) }
            porReunion[t.reunionId, default: []].append(t)
        }
        return orden.map { id in
            let lista = porReunion[id] ?? []
            let cliente = lista.first?.cliente.map { "\($0) · " } ?? ""
            return (id, cliente + (lista.first?.reunion ?? "Reunión"), lista)
        }
    }

    var body: some View {
        List {
            if let error { Text(error).font(.footnote).foregroundStyle(.orange) }
            ForEach(grupos, id: \.id) { grupo in
                Section {
                    ForEach(grupo.tareas) { t in fila(t) }
                } header: {
                    NavigationLink {
                        DetalleView(id: grupo.id, tituloInicial: grupo.tareas.first?.reunion ?? "")
                    } label: {
                        Text(grupo.titulo).textCase(nil)
                    }
                }
            }
        }
        .overlay {
            if tareas.isEmpty && !cargando {
                ContentUnavailableView("Nada pendiente", systemImage: "checkmark.circle",
                                       description: Text("Acá aparecen las tareas que salen de tus reuniones."))
            }
        }
        .navigationTitle("Pendientes")
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Toggle(isOn: $verHechas) { Text("Hechas") }.toggleStyle(.button)
            }
        }
        .refreshable { await cargar() }
        .task(id: verHechas) { await cargar() }
    }

    private func fila(_ t: Punto) -> some View {
        Button { Task { await alternar(t) } } label: {
            HStack(alignment: .top, spacing: 10) {
                Image(systemName: t.hecho ? "checkmark.circle.fill" : "circle")
                    .font(.title3)
                    .foregroundStyle(t.hecho ? Color.green : Color.secondary)
                VStack(alignment: .leading, spacing: 2) {
                    Text(t.texto).strikethrough(t.hecho).foregroundStyle(t.hecho ? .secondary : .primary)
                    let detalle = [t.quien, t.fechaLegible].compactMap { $0 }.joined(separator: " · ")
                    if !detalle.isEmpty {
                        Text(detalle).font(.caption).foregroundStyle(t.vencida ? Color.red : Color.secondary)
                    }
                }
            }
        }
        .buttonStyle(.plain)
    }

    private func cargar() async {
        defer { cargando = false }
        do {
            tareas = try await API(ajustes: ajustes).pendientes(todas: verHechas)
            error = nil
        } catch { self.error = error.localizedDescription }
    }

    private func alternar(_ t: Punto) async {
        guard let i = tareas.firstIndex(where: { $0.id == t.id }) else { return }
        tareas[i].hecho.toggle()
        do {
            try await API(ajustes: ajustes).marcarPunto(t.id, hecho: tareas[i].hecho)
        } catch {
            if let j = tareas.firstIndex(where: { $0.id == t.id }) { tareas[j].hecho = t.hecho }
            self.error = error.localizedDescription
        }
    }
}
