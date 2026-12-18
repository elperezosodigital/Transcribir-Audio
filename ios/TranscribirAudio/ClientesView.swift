import SwiftUI

/// Tus clientes: cada uno junta sus reuniones, lo pendiente y lo acordado.
struct ClientesView: View {
    @Environment(Ajustes.self) private var ajustes
    @State private var clientes: [Cliente] = []
    @State private var cargando = true
    @State private var error: String?
    @State private var creando = false
    @State private var nombreNuevo = ""

    var body: some View {
        List {
            if let error { Text(error).font(.footnote).foregroundStyle(.orange) }
            ForEach(clientes) { c in
                NavigationLink {
                    FichaClienteView(id: c.id, nombreInicial: c.nombre)
                } label: {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(c.nombre).font(.headline)
                        Text("\(c.reuniones ?? 0) reuniones · \(c.pendientes ?? 0) pendientes")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                }
            }
        }
        .overlay {
            if clientes.isEmpty && !cargando {
                ContentUnavailableView("Sin clientes", systemImage: "person.2",
                                       description: Text("Creá un cliente y asignale sus reuniones desde el menú de cada reunión."))
            }
        }
        .navigationTitle("Clientes")
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Button { nombreNuevo = ""; creando = true } label: { Image(systemName: "plus") }
            }
        }
        .alert("Cliente nuevo", isPresented: $creando) {
            TextField("Nombre", text: $nombreNuevo)
            Button("Crear") { Task { await crear() } }
            Button("Cancelar", role: .cancel) {}
        }
        .refreshable { await cargar() }
        .task { await cargar() }
    }

    private func cargar() async {
        defer { cargando = false }
        do {
            clientes = try await API(ajustes: ajustes).clientes()
            error = nil
        } catch { self.error = error.localizedDescription }
    }

    private func crear() async {
        let nombre = nombreNuevo.trimmingCharacters(in: .whitespaces)
        guard !nombre.isEmpty else { return }
        do {
            try await API(ajustes: ajustes).crearCliente(nombre: nombre)
            await cargar()
        } catch { self.error = error.localizedDescription }
    }
}

/// Todo lo de un cliente, para repasar antes de la próxima visita.
struct FichaClienteView: View {
    let id: Int
    let nombreInicial: String

    @Environment(Ajustes.self) private var ajustes
    @Environment(\.dismiss) private var cerrar
    @State private var ficha: FichaCliente?
    @State private var error: String?
    @State private var editando = false
    @State private var confirmarBorrado = false

    var body: some View {
        List {
            if let error { Text(error).font(.footnote).foregroundStyle(.orange) }
            if let f = ficha {
                if let notas = f.notas, !notas.isEmpty {
                    Section("Notas") { Text(notas) }
                }
                if let instrucciones = f.instrucciones, !instrucciones.isEmpty {
                    Section("Instrucciones para el resumen") { Text(instrucciones).foregroundStyle(.secondary) }
                }
                if !f.pendientes.isEmpty {
                    Section("Pendiente") {
                        ForEach(f.pendientes) { p in
                            Button { Task { await hecha(p) } } label: {
                                HStack(alignment: .top, spacing: 10) {
                                    Image(systemName: "circle").foregroundStyle(.secondary)
                                    VStack(alignment: .leading, spacing: 2) {
                                        Text(p.texto).foregroundStyle(.primary)
                                        let detalle = [p.quien, p.fechaLegible].compactMap { $0 }.joined(separator: " · ")
                                        if !detalle.isEmpty {
                                            Text(detalle).font(.caption).foregroundStyle(p.vencida ? Color.red : Color.secondary)
                                        }
                                    }
                                }
                            }
                            .buttonStyle(.plain)
                        }
                    }
                }
                lista("Fechas", f.fechas, icono: "calendar")
                lista("Preguntas abiertas", f.preguntas, icono: "questionmark.circle")
                lista("Lo acordado", f.decisiones, icono: "checkmark.seal")
                Section("Reuniones") {
                    if f.reuniones.isEmpty {
                        Text("Todavía no tiene reuniones. Asignalas desde el menú de cada reunión.")
                            .font(.footnote).foregroundStyle(.secondary)
                    }
                    ForEach(f.reuniones) { r in
                        NavigationLink {
                            DetalleView(id: r.id, tituloInicial: r.titulo)
                        } label: {
                            FilaReunion(reunion: r)
                        }
                    }
                }
                Section {
                    Button("Borrar cliente", role: .destructive) { confirmarBorrado = true }
                } footer: {
                    Text("Las reuniones no se borran: quedan sin cliente.")
                }
            } else if error == nil {
                ProgressView()
            }
        }
        .navigationTitle(ficha?.nombre ?? nombreInicial)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Button("Editar") { editando = true }.disabled(ficha == nil)
            }
        }
        .sheet(isPresented: $editando, onDismiss: { Task { await cargar() } }) {
            if let ficha { EditarClienteView(ficha: ficha) }
        }
        .confirmationDialog("¿Borrar este cliente?", isPresented: $confirmarBorrado, titleVisibility: .visible) {
            Button("Borrar", role: .destructive) { Task { await borrar() } }
            Button("Cancelar", role: .cancel) {}
        }
        .refreshable { await cargar() }
        .task { await cargar() }
    }

    @ViewBuilder
    private func lista(_ titulo: String, _ puntos: [Punto], icono: String) -> some View {
        if !puntos.isEmpty {
            Section(titulo) {
                ForEach(puntos) { p in
                    Label {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(p.texto)
                            let detalle = [p.fechaLegible, p.reunion].compactMap { $0 }.joined(separator: " · ")
                            if !detalle.isEmpty { Text(detalle).font(.caption).foregroundStyle(.secondary) }
                        }
                    } icon: {
                        Image(systemName: icono)
                    }
                }
            }
        }
    }

    private func cargar() async {
        do {
            ficha = try await API(ajustes: ajustes).fichaCliente(id)
            error = nil
        } catch { self.error = error.localizedDescription }
    }

    private func hecha(_ p: Punto) async {
        do {
            try await API(ajustes: ajustes).marcarPunto(p.id, hecho: true)
            await cargar()
        } catch { self.error = error.localizedDescription }
    }

    private func borrar() async {
        do {
            try await API(ajustes: ajustes).borrarCliente(id)
            cerrar()
        } catch { self.error = error.localizedDescription }
    }
}

struct EditarClienteView: View {
    let ficha: FichaCliente

    @Environment(Ajustes.self) private var ajustes
    @Environment(\.dismiss) private var cerrar
    @State private var nombre = ""
    @State private var notas = ""
    @State private var idioma = ""
    @State private var palabras = ""
    @State private var instrucciones = ""
    @State private var error: String?

    var body: some View {
        NavigationStack {
            Form {
                Section("Nombre") { TextField("Nombre", text: $nombre) }
                Section {
                    Picker("Idioma de las reuniones", selection: $idioma) {
                        Text("Detectar solo").tag("")
                        Text("Inglés").tag("en")
                        Text("Español").tag("es")
                    }
                } footer: {
                    Text("Si con este cliente siempre hablan en el mismo idioma, elegirlo evita que el server se confunda.")
                }
                Section {
                    TextField("Una palabra o nombre por línea", text: $palabras, axis: .vertical).lineLimit(3 ... 8)
                        .autocorrectionDisabled()
                } header: {
                    Text("Palabras de este cliente")
                } footer: {
                    Text("Nombres de personas, calles, marcas y materiales que se nombran con este cliente, para que el server los escriba bien.")
                }
                Section {
                    TextField("Ej.: anotá siempre el color y la marca de cada material", text: $instrucciones, axis: .vertical)
                        .lineLimit(2 ... 6)
                } header: {
                    Text("Instrucciones para el resumen")
                } footer: {
                    Text("Lo que la IA tiene que tener en cuenta en los resúmenes de las reuniones con este cliente.")
                }
                Section("Notas") {
                    TextField("Dirección, teléfono, lo que quieras recordar", text: $notas, axis: .vertical).lineLimit(3 ... 10)
                }
                if let error { Section { Text(error).foregroundStyle(.orange) } }
            }
            .navigationTitle("Editar cliente")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancelar") { cerrar() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Guardar") { Task { await guardar() } }
                        .disabled(nombre.trimmingCharacters(in: .whitespaces).isEmpty)
                }
            }
            .onAppear {
                nombre = ficha.nombre
                notas = ficha.notas ?? ""
                idioma = ficha.idioma ?? ""
                palabras = ficha.palabras ?? ""
                instrucciones = ficha.instrucciones ?? ""
            }
        }
    }

    private func guardar() async {
        do {
            try await API(ajustes: ajustes).guardarCliente(ficha.id, nombre: nombre, notas: notas, idioma: idioma, palabras: palabras,
                                                           instrucciones: instrucciones)
            cerrar()
        } catch { self.error = error.localizedDescription }
    }
}
