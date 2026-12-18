import EventKitUI
import SwiftUI

/// Los puntos clave de una reunión: momentos marcados, tareas, fechas, decisiones, preguntas abiertas,
/// capítulos, datos de la obra y tus notas. Tocar un punto hace sonar ese momento de la grabación.
struct PuntosView: View {
    let reunion: Reunion
    /// Segundo que está sonando, para marcar ese momento (nil si no se cargó el audio)
    var tiempoActual: Double?
    var irA: (Double) -> Void = { _ in }
    var alCambiar: () -> Void = {}

    @Environment(Ajustes.self) private var ajustes
    @State private var puntos: [Punto] = []
    @State private var error: String?
    @State private var aviso: String?
    @State private var paraAgenda: Punto?
    @State private var tareaNueva = ""
    @State private var notas = ""
    @State private var editandoNotas = false
    @State private var pidiendo = false

    private func de(_ tipo: String) -> [Punto] { puntos.filter { $0.tipo == tipo } }
    private var marcas: [Marca] { reunion.marcas ?? [] }
    private var sacando: Bool { reunion.puntosEstado == "pendiente" || pidiendo }

    var body: some View {
        List {
            if let error { Text(error).font(.footnote).foregroundStyle(.orange) }
            if let aviso { Text(aviso).font(.footnote).foregroundStyle(.secondary) }

            if puntos.isEmpty && (reunion.capitulos ?? []).isEmpty && !reunion.segmentos.isEmpty {
                Section {
                    Text(sacando ? "El server está sacando los puntos clave. Aparecen solos en unos minutos."
                        : reunion.puntosEstado == "error" ? "No se pudieron sacar los puntos clave. Probá de nuevo."
                        : "Esta reunión todavía no tiene puntos clave.")
                        .font(.footnote).foregroundStyle(.secondary)
                    if !sacando {
                        Button { Task { await sacar() } } label: { Label("Sacar puntos clave", systemImage: "sparkles") }
                    }
                }
            }

            Section("Tareas") {
                ForEach(de("tarea")) { p in filaTarea(p) }
                    .onDelete { indices in borrar(de("tarea"), indices) }
                HStack {
                    TextField("Agregar una tarea", text: $tareaNueva)
                        .onSubmit { Task { await agregarTarea() } }
                    if !tareaNueva.trimmingCharacters(in: .whitespaces).isEmpty {
                        Button { Task { await agregarTarea() } } label: { Image(systemName: "plus.circle.fill") }
                            .buttonStyle(.borderless)
                    }
                }
            }

            if !de("fecha").isEmpty {
                Section("Fechas para la agenda") {
                    ForEach(de("fecha")) { p in
                        HStack(alignment: .top) {
                            Button { tocar(p) } label: {
                                VStack(alignment: .leading, spacing: 2) {
                                    Text(p.texto).foregroundStyle(.primary)
                                    Text(p.fechaLegible ?? "").font(.caption).foregroundStyle(.secondary)
                                }
                            }
                            .buttonStyle(.plain)
                            Spacer()
                            Button { paraAgenda = p } label: { Image(systemName: "calendar.badge.plus") }
                                .buttonStyle(.borderless)
                        }
                    }
                    .onDelete { indices in borrar(de("fecha"), indices) }
                }
            }

            seccion("Decisiones y acuerdos", "decision", icono: "checkmark.seal")
            seccion("Preguntas abiertas", "pregunta", icono: "questionmark.circle")

            Section {
                ForEach(marcas) { m in
                    Button { irA(m.seg) } label: {
                        HStack(alignment: .firstTextBaseline, spacing: 10) {
                            Text(Formato.marca(m.seg)).font(.caption.monospacedDigit()).foregroundStyle(Color.accentColor)
                            Text(m.nota.isEmpty ? "Momento marcado" : m.nota).foregroundStyle(.primary)
                        }
                    }
                    .buttonStyle(.plain)
                }
                .onDelete { indices in
                    var nuevas = marcas
                    nuevas.remove(atOffsets: indices)
                    Task { await guardar(marcas: nuevas) }
                }
                if let tiempoActual {
                    Button {
                        Task { await guardar(marcas: marcas + [Marca(seg: (tiempoActual * 10).rounded() / 10, nota: "")]) }
                    } label: {
                        Label("Marcar el momento que está sonando (\(Formato.marca(tiempoActual)))", systemImage: "flag")
                    }
                }
            } header: {
                Text("Momentos marcados")
            } footer: {
                if marcas.isEmpty && tiempoActual == nil {
                    Text("Marcá momentos importantes mientras grabás con el iPhone, o dale play y marcá mientras escuchás.")
                }
            }

            FotosSeccion(reunion: reunion, tiempoActual: tiempoActual, irA: irA, alCambiar: alCambiar)

            if let capitulos = reunion.capitulos, !capitulos.isEmpty {
                Section("Capítulos") {
                    ForEach(capitulos) { c in
                        Button { irA(c.inicio) } label: {
                            HStack(alignment: .firstTextBaseline, spacing: 10) {
                                Text(Formato.marca(c.inicio)).font(.caption.monospacedDigit()).foregroundStyle(Color.accentColor)
                                Text(c.titulo).foregroundStyle(.primary)
                            }
                        }
                        .buttonStyle(.plain)
                    }
                }
            }

            if let d = reunion.datos, !d.vacio {
                Section("Datos de la obra") {
                    dato("Cliente", d.cliente)
                    dato("Dirección", d.direccion)
                    dato("Presupuesto", d.presupuesto)
                    dato("Precio acordado", d.precioAcordado)
                    dato("Plazos", d.plazos)
                    dato("Próxima visita", d.proximaVisita)
                    dato("Ambientes", d.ambientes?.joined(separator: ", "))
                    dato("Materiales", d.materiales?.joined(separator: "\n"))
                    dato("Medidas", d.medidas?.joined(separator: "\n"))
                }
            }

            Section("Tus notas") {
                if editandoNotas {
                    TextField("Lo que quieras recordar de esta reunión", text: $notas, axis: .vertical).lineLimit(3 ... 10)
                    Button("Guardar notas") { Task { await guardarNotas() } }
                } else {
                    if !notas.isEmpty { Text(notas) }
                    Button(notas.isEmpty ? "Escribir notas" : "Editar notas") { editandoNotas = true }
                }
            }

            if let etiquetas = reunion.etiquetas, !etiquetas.isEmpty {
                Section("Etiquetas") {
                    Text(etiquetas.map { "#\($0)" }.joined(separator: "  ")).foregroundStyle(.secondary)
                }
            }

            if !reunion.segmentos.isEmpty {
                Section {
                    Button { Task { await seguimiento("en") } } label: { Label("Mensaje para el cliente (inglés)", systemImage: "envelope") }
                    Button { Task { await seguimiento("es") } } label: { Label("Mensaje para el cliente (español)", systemImage: "envelope") }
                    if !puntos.isEmpty || !(reunion.capitulos ?? []).isEmpty {
                        Button { Task { await sacar() } } label: { Label("Volver a sacar los puntos clave", systemImage: "arrow.clockwise") }
                            .disabled(sacando)
                    }
                } footer: {
                    Text("Los puntos los saca la IA de tu server y puede equivocarse: revisá fechas y montos tocando cada punto para escuchar ese momento. El mensaje para el cliente aparece en la pestaña Chat.")
                }
            }
        }
        .listStyle(.insetGrouped)
        .sheet(item: $paraAgenda) { p in
            EditorEvento(titulo: p.texto, inicio: p.dia ?? Date(), todoElDia: p.hora == nil,
                         notas: "De la reunión: \(reunion.titulo)").ignoresSafeArea()
        }
        .onAppear { sincronizar() }
        .onChange(of: reunion.puntos) { sincronizar() }
        .onChange(of: reunion.notas) { sincronizar() }
    }

    private func sincronizar() {
        puntos = reunion.puntos ?? []
        if !editandoNotas { notas = reunion.notas ?? "" }
    }

    @ViewBuilder
    private func filaTarea(_ p: Punto) -> some View {
        HStack(alignment: .top, spacing: 10) {
            Button { Task { await alternar(p) } } label: {
                Image(systemName: p.hecho ? "checkmark.circle.fill" : "circle")
                    .font(.title3)
                    .foregroundStyle(p.hecho ? Color.green : Color.secondary)
            }
            .buttonStyle(.borderless)
            Button { tocar(p) } label: {
                VStack(alignment: .leading, spacing: 2) {
                    Text(p.texto).strikethrough(p.hecho).foregroundStyle(p.hecho ? .secondary : .primary)
                    let detalle = [p.quien, p.fechaLegible].compactMap { $0 }.joined(separator: " · ")
                    if !detalle.isEmpty {
                        Text(detalle).font(.caption).foregroundStyle(p.vencida ? Color.red : Color.secondary)
                    }
                    cita(p)
                }
            }
            .buttonStyle(.plain)
            Spacer()
            if p.fecha != nil && !p.hecho {
                Button { paraAgenda = p } label: { Image(systemName: "calendar.badge.plus") }
                    .buttonStyle(.borderless)
            }
        }
    }

    @ViewBuilder
    private func seccion(_ titulo: String, _ tipo: String, icono: String) -> some View {
        if !de(tipo).isEmpty {
            Section(titulo) {
                ForEach(de(tipo)) { p in
                    Button { tocar(p) } label: {
                        Label {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(p.texto).foregroundStyle(.primary)
                                cita(p)
                            }
                        } icon: { Image(systemName: icono) }
                    }
                    .buttonStyle(.plain)
                }
                .onDelete { indices in borrar(de(tipo), indices) }
            }
        }
    }

    /// La frase exacta de la grabación de donde sale el punto, para verificar que la IA no inventó.
    @ViewBuilder
    private func cita(_ p: Punto) -> some View {
        if let cita = p.cita, !cita.isEmpty {
            Text("“\(cita)”").font(.caption).italic().foregroundStyle(.secondary).lineLimit(3)
        }
    }

    @ViewBuilder
    private func dato(_ nombre: String, _ valor: String?) -> some View {
        if let valor, !valor.isEmpty {
            VStack(alignment: .leading, spacing: 2) {
                Text(nombre).font(.caption).foregroundStyle(.secondary)
                Text(valor)
            }
        }
    }

    private func tocar(_ p: Punto) {
        if let inicio = p.inicio { irA(inicio) }
    }

    private func alternar(_ p: Punto) async {
        guard let i = puntos.firstIndex(where: { $0.id == p.id }) else { return }
        puntos[i].hecho.toggle()
        do {
            try await API(ajustes: ajustes).marcarPunto(p.id, hecho: puntos[i].hecho)
        } catch {
            if let j = puntos.firstIndex(where: { $0.id == p.id }) { puntos[j].hecho = p.hecho }
            self.error = error.localizedDescription
        }
    }

    private func borrar(_ lista: [Punto], _ indices: IndexSet) {
        let ids = indices.map { lista[$0].id }
        puntos.removeAll { ids.contains($0.id) }
        Task {
            do {
                let api = try API(ajustes: ajustes)
                for id in ids { try await api.borrarPunto(id) }
            } catch { self.error = error.localizedDescription }
            alCambiar()
        }
    }

    private func agregarTarea() async {
        let texto = tareaNueva.trimmingCharacters(in: .whitespaces)
        guard !texto.isEmpty else { return }
        do {
            try await API(ajustes: ajustes).agregarPunto(reunion.id, tipo: "tarea", texto: texto)
            tareaNueva = ""
            alCambiar()
        } catch { self.error = error.localizedDescription }
    }

    private func guardar(marcas: [Marca]) async {
        do {
            try await API(ajustes: ajustes).guardarMarcas(reunion.id, marcas)
            alCambiar()
        } catch { self.error = error.localizedDescription }
    }

    private func guardarNotas() async {
        do {
            try await API(ajustes: ajustes).guardarNotas(reunion.id, notas)
            editandoNotas = false
            alCambiar()
        } catch { self.error = error.localizedDescription }
    }

    private func sacar() async {
        do {
            try await API(ajustes: ajustes).sacarPuntos(reunion.id)
            pidiendo = true
            aviso = "Pedido al server. Tarda unos minutos; esta pantalla se actualiza sola."
            alCambiar()
        } catch { self.error = error.localizedDescription }
    }

    private func seguimiento(_ idioma: String) async {
        do {
            try await API(ajustes: ajustes).pedirSeguimiento(reunion.id, idioma: idioma)
            aviso = "Listo: el mensaje va a aparecer en la pestaña Chat en unos minutos."
        } catch { self.error = error.localizedDescription }
    }
}

/// La pantalla de iOS para crear un evento en el calendario, ya con el título y la fecha puestos.
struct EditorEvento: UIViewControllerRepresentable {
    let titulo: String
    let inicio: Date
    let todoElDia: Bool
    let notas: String

    @Environment(\.dismiss) private var cerrar

    func makeCoordinator() -> Coordinador { Coordinador(alTerminar: { cerrar() }) }

    func makeUIViewController(context: Context) -> EKEventEditViewController {
        let almacen = EKEventStore()
        let evento = EKEvent(eventStore: almacen)
        evento.title = titulo
        evento.startDate = inicio
        evento.endDate = inicio.addingTimeInterval(3600)
        evento.isAllDay = todoElDia
        evento.notes = notas
        let pantalla = EKEventEditViewController()
        pantalla.eventStore = almacen
        pantalla.event = evento
        pantalla.editViewDelegate = context.coordinator
        return pantalla
    }

    func updateUIViewController(_ pantalla: EKEventEditViewController, context: Context) {}

    final class Coordinador: NSObject, EKEventEditViewDelegate {
        let alTerminar: () -> Void

        init(alTerminar: @escaping () -> Void) { self.alTerminar = alTerminar }

        func eventEditViewController(_ controller: EKEventEditViewController, didCompleteWith action: EKEventEditViewAction) {
            alTerminar()
        }
    }
}
