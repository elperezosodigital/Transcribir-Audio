import SwiftUI
import UniformTypeIdentifiers

struct ListaView: View {
    @Environment(Ajustes.self) private var ajustes
    @State private var reuniones: [ResumenReunion] = []
    @State private var buscar = ""
    @State private var error: String?
    @State private var cargando = false
    @State private var mostrarAjustes = false
    @State private var mostrarGrabadora = false
    @State private var elegirArchivo = false
    @State private var subiendo = false
    @State private var renombrando: ResumenReunion?
    @State private var nuevoTitulo = ""
    @State private var resultados: [ResultadoBusqueda] = []
    @State private var buscando = false
    @State private var grabarYa = false
    @State private var mostrarUnir = false
    @State private var versionServer: VersionServidor?
    @State private var versionRevisada = Date.distantPast
    private let navegacion = Navegacion.shared
    private let cola = ColaSubidas.shared

    private var hayTrabajo: Bool { reuniones.contains { $0.estado.enProceso } }

    var body: some View {
        NavigationStack {
            Group {
                if !ajustes.configurado {
                    ContentUnavailableView {
                        Label("Iniciá sesión", systemImage: "person.crop.circle")
                    } description: {
                        Text("Entrá con tu usuario del equipo para ver tus reuniones.")
                    } actions: {
                        Button("Iniciar sesión") { mostrarAjustes = true }.buttonStyle(.borderedProminent)
                    }
                } else if !buscar.trimmingCharacters(in: .whitespaces).isEmpty {
                    // Al buscar se muestra en qué reunión y en qué minuto se dijo
                    BusquedaView(resultados: resultados, buscando: buscando)
                } else if reuniones.isEmpty && !cargando {
                    ContentUnavailableView(
                        buscar.isEmpty ? "Todavía no hay reuniones" : "Sin resultados",
                        systemImage: buscar.isEmpty ? "waveform" : "magnifyingglass",
                        description: Text(error ?? (buscar.isEmpty ? "Cuando grabes con Plaud van a aparecer acá solas." : ""))
                    )
                } else {
                    lista
                }
            }
            .navigationTitle("Reuniones")
            .navigationDestination(for: ResumenReunion.self) { r in
                DetalleView(id: r.id, tituloInicial: r.titulo)
            }
            .searchable(text: $buscar, prompt: "Buscar en todas las grabaciones")
            .refreshable { await cargar(revisarPlaud: true) }
            .toolbar {
                ToolbarItemGroup(placement: .topBarLeading) {
                    Button { mostrarAjustes = true } label: { Image(systemName: "person.crop.circle") }
                    if ajustes.configurado {
                        NavigationLink { PreguntarTodoView() } label: { Image(systemName: "sparkles") }
                    }
                }
                ToolbarItemGroup(placement: .topBarTrailing) {
                    if ajustes.configurado {
                        NavigationLink { PendientesView() } label: { Image(systemName: "checklist") }
                        NavigationLink { ClientesView() } label: { Image(systemName: "folder") }
                    }
                }
                ToolbarItem(placement: .topBarTrailing) {
                    Menu {
                        Button { mostrarGrabadora = true } label: { Label("Grabar con el iPhone", systemImage: "mic") }
                        Button { elegirArchivo = true } label: { Label("Subir un audio", systemImage: "square.and.arrow.up") }
                        Button { mostrarUnir = true } label: { Label("Unir grabaciones", systemImage: "link") }
                    } label: {
                        if subiendo { ProgressView() } else { Image(systemName: "plus") }
                    }
                    .disabled(!ajustes.configurado || subiendo)
                }
            }
            .sheet(isPresented: $mostrarAjustes, onDismiss: { Task { await cargar() } }) { AjustesView() }
            .sheet(isPresented: $mostrarGrabadora, onDismiss: { grabarYa = false }) {
                GrabadoraView(empezarYa: grabarYa) { archivo, titulo, marcas, notas, fotos in
                    Task { await subir(archivo, titulo: titulo, marcas: marcas, notas: notas, fotos: fotos, esGrabacion: true) }
                }
            }
            .sheet(isPresented: $mostrarUnir, onDismiss: { Task { await cargar() } }) {
                UnirView(reuniones: reuniones.filter { $0.estado == .listo })
            }
            // El atajo "Grabar reunión" (Siri, Atajos, botón de acción) abre la grabadora y empieza a grabar
            .onChange(of: navegacion.grabarAhora, initial: true) { _, pedido in
                guard pedido, ajustes.configurado else { return }
                navegacion.grabarAhora = false
                grabarYa = true
                mostrarGrabadora = true
            }
            // Audios abiertos con la app desde WhatsApp, Mail o Archivos
            .onChange(of: navegacion.archivosEntrantes, initial: true) { _, archivos in
                guard !archivos.isEmpty, ajustes.configurado else { return }
                navegacion.archivosEntrantes = []
                Task {
                    for url in archivos { await subirElegido(url) }
                }
            }
            .fileImporter(isPresented: $elegirArchivo, allowedContentTypes: [.audio, .mpeg4Movie, .movie]) { resultado in
                if case let .success(url) = resultado { Task { await subirElegido(url) } }
            }
            .alert("Cambiar título", isPresented: Binding(get: { renombrando != nil }, set: { if !$0 { renombrando = nil } })) {
                TextField("Título", text: $nuevoTitulo)
                Button("Guardar") { if let r = renombrando { Task { await renombrar(r) } } }
                Button("Cancelar", role: .cancel) {}
            }
            .task(id: ajustes.token) {
                if ajustes.configurado { await cargar() } else { reuniones = [] }
            }
            .task(id: buscar) {
                try? await Task.sleep(for: .milliseconds(300))
                if Task.isCancelled { return }
                // Mientras se busca se muestran los resultados, no la lista: no hace falta pedirla en cada letra
                if buscar.trimmingCharacters(in: .whitespaces).isEmpty { await cargar() }
                await buscarEnTodo()
            }
            .task(id: hayTrabajo) {
                // Mientras el server está trabajando, refresca cada 15 segundos
                while hayTrabajo && !Task.isCancelled {
                    try? await Task.sleep(for: .seconds(15))
                    await cargar()
                }
            }
        }
    }

    private var lista: some View {
        List {
            if let error {
                Text(error).font(.footnote).foregroundStyle(.red)
            }
            if let v = versionServer, v.hayAppNueva {
                AvisoAppNueva(version: v)
            }
            if !cola.pendientes.isEmpty {
                HStack {
                    Label("\(cola.pendientes.count) grabación(es) sin enviar: se mandan solas cuando haya conexión",
                          systemImage: "icloud.slash")
                        .font(.footnote)
                    Spacer()
                    if cola.mandando { ProgressView() } else {
                        Button("Enviar") { Task { await cargar() } }.buttonStyle(.bordered).font(.footnote)
                    }
                }
            }
            ForEach(reuniones) { r in
                NavigationLink(value: r) { FilaReunion(reunion: r) }
                    .swipeActions {
                        Button(role: .destructive) { Task { await borrar(r) } } label: { Label("Borrar", systemImage: "trash") }
                        Button { nuevoTitulo = r.titulo; renombrando = r } label: { Label("Título", systemImage: "pencil") }
                    }
            }
        }
        .listStyle(.plain)
    }

    private func cargar(revisarPlaud: Bool = false) async {
        guard ajustes.configurado else { return }
        cargando = true
        defer { cargando = false }
        do {
            let api = try API(ajustes: ajustes)
            await cola.mandar(con: api)  // lo que quedó sin enviar por falta de conexión
            if revisarPlaud { try? await api.revisarAhora() }
            let nuevas = try await api.reuniones()
            if nuevas != reuniones { reuniones = nuevas }  // si nada cambió, la lista no se redibuja
            error = nil
            // la versión del server cambia pocas veces: se pregunta cada media hora, no en cada refresco
            if Date().timeIntervalSince(versionRevisada) > 1800, let v = try? await api.version() {
                versionServer = v
                versionRevisada = Date()
            }
        } catch ErrorAPI.sesionVencida {
            reuniones = []
            ajustes.olvidarSesion()
            mostrarAjustes = true
        } catch {
            self.error = error.localizedDescription
        }
    }

    private func buscarEnTodo() async {
        let texto = buscar.trimmingCharacters(in: .whitespaces)
        guard ajustes.configurado, !texto.isEmpty else {
            resultados = []
            return
        }
        buscando = true
        defer { buscando = false }
        if let encontrados = try? await API(ajustes: ajustes).buscarEnTodo(texto), !Task.isCancelled {
            resultados = encontrados
        }
    }

    private func subirElegido(_ url: URL) async {
        let acceso = url.startAccessingSecurityScopedResource()
        defer { if acceso { url.stopAccessingSecurityScopedResource() } }
        await subir(url, titulo: url.deletingPathExtension().lastPathComponent)
        // lo que llega de otra app queda en la carpeta Inbox de la app: ya no hace falta
        if url.path().contains("/Inbox/") { try? FileManager.default.removeItem(at: url) }
    }

    /// esGrabacion: viene de la grabadora del iPhone; si no hay conexión queda guardada para mandarla después.
    private func subir(_ archivo: URL, titulo: String?, marcas: [Marca] = [], notas: String = "",
                       fotos: [(Data, Double?)] = [], esGrabacion: Bool = false) async {
        subiendo = true
        defer { subiendo = false }
        do {
            let api = try API(ajustes: ajustes)
            let id = try await api.subir(archivo: archivo, titulo: titulo, marcas: marcas, notas: notas)
            for foto in fotos { try? await api.subirFoto(id, jpeg: foto.0, seg: foto.1) }
            if esGrabacion { try? FileManager.default.removeItem(at: archivo) }
            await cargar()
        } catch {
            let sinConexion = error is URLError
            if esGrabacion || sinConexion,
               (try? cola.agregar(audio: archivo, titulo: titulo, marcas: marcas, notas: notas, fotos: fotos)) != nil {
                if esGrabacion { try? FileManager.default.removeItem(at: archivo) }
                self.error = "Sin conexión con el server: la grabación quedó guardada y se manda sola después."
            } else {
                self.error = "No se pudo subir: \(error.localizedDescription)"
            }
        }
    }

    private func renombrar(_ r: ResumenReunion) async {
        do {
            try await API(ajustes: ajustes).renombrar(r.id, titulo: nuevoTitulo)
            await cargar()
        } catch { self.error = error.localizedDescription }
    }

    private func borrar(_ r: ResumenReunion) async {
        do {
            try await API(ajustes: ajustes).borrar(r.id)
            reuniones.removeAll { $0.id == r.id }
        } catch { self.error = error.localizedDescription }
    }
}

struct FilaReunion: View {
    let reunion: ResumenReunion

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(alignment: .firstTextBaseline) {
                Image(systemName: reunion.origen == "plaud" ? "waveform.circle" : "iphone")
                    .foregroundStyle(.secondary)
                Text(reunion.titulo).font(.headline).lineLimit(2)
            }
            HStack(spacing: 8) {
                Text(Formato.fechaLegible(reunion.grabadaEn ?? reunion.actualizadaEn))
                if !Formato.duracion(reunion.duracionSeg).isEmpty {
                    Text("·")
                    Text(Formato.duracion(reunion.duracionSeg))
                }
                Spacer()
                EtiquetaEstado(estado: reunion.estado)
            }
            .font(.caption)
            .foregroundStyle(.secondary)
            if let vista = reunion.vistaPrevia, !vista.isEmpty {
                Text(vista.replacingOccurrences(of: "## Resumen", with: "").trimmingCharacters(in: .whitespacesAndNewlines))
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
                    .lineLimit(2)
            }
            if let etiquetas = reunion.etiquetas, !etiquetas.isEmpty {
                Text(etiquetas.map { "#\($0)" }.joined(separator: "  "))
                    .font(.caption)
                    .foregroundStyle(Color.accentColor)
                    .lineLimit(1)
            }
        }
        .padding(.vertical, 4)
    }
}

struct EtiquetaEstado: View {
    let estado: EstadoReunion

    var body: some View {
        if estado != .listo {
            HStack(spacing: 4) {
                if estado.enProceso { ProgressView().controlSize(.mini) }
                Text(estado.texto)
            }
            .padding(.horizontal, 6)
            .padding(.vertical, 2)
            .background(estado == .error ? Color.red.opacity(0.15) : Color.secondary.opacity(0.15), in: Capsule())
            .foregroundStyle(estado == .error ? .red : .secondary)
        }
    }
}
