import SwiftUI
import UIKit

struct DetalleView: View {
    let id: Int
    let tituloInicial: String
    /// Si se llega desde la búsqueda: abre la transcripción y hace sonar ese segundo
    var saltarA: Double? = nil

    @Environment(Ajustes.self) private var ajustes
    @State private var reunion: Reunion?
    @State private var textoCompleto = ""
    @State private var pestana = 0
    @State private var error: String?
    @State private var reproductor = Reproductor()
    @State private var bajandoAudio = false
    @State private var buscarEnTexto = ""
    @State private var mostrarHablantes = false
    @State private var mostrarPlantillas = false
    @State private var formatoPendiente: FormatoExportar?
    @State private var archivo: ArchivoCompartido?
    @State private var exportando = false
    @State private var preguntarQueIncluir = false
    @State private var recarga = 0
    @State private var yaSalto = false
    @State private var clientes: [Cliente] = []
    @State private var corrigiendo = false
    @State private var palabraMal = ""
    @State private var palabraBien = ""
    @State private var sinMuletillas = false
    @State private var mostrarEstadisticas = false
    @State private var confirmarBorrarAudio = false
    /// Lo último que mandó el server de esta reunión: si llega igual, no se vuelve a armar la pantalla
    @State private var ultimosDatos: Data?
    @State private var clientesCargados = false
    /// Los montos de plata que se dijeron: [posición de la frase: sus montos]
    @State private var montos: [Int: [Monto]] = [:]
    @State private var soloPrecios = false
    /// El precio que se está escuchando
    @State private var montoSonando: Monto?

    var body: some View {
        VStack(spacing: 0) {
            Picker("", selection: $pestana) {
                Text("Resumen").tag(0)
                Text("Texto").tag(1)
                Text("Puntos").tag(4)
                Text("Mapa").tag(2)
                Text("Chat").tag(3)
            }
            .pickerStyle(.segmented)
            .padding()

            if let reunion {
                if reunion.estado.enProceso {
                    Label("\(reunion.estado.texto)… se actualiza solo", systemImage: "hourglass")
                        .font(.footnote).foregroundStyle(.secondary).padding(.bottom, 8)
                }
                if let e = reunion.error, !e.isEmpty {
                    Text(e).font(.footnote).foregroundStyle(.orange).padding(.horizontal).padding(.bottom, 8)
                }
                if let error {
                    Text(error).font(.footnote).foregroundStyle(.orange).padding(.horizontal).padding(.bottom, 8)
                }
                switch pestana {
                case 0: resumen(reunion)
                case 1: transcripcion(reunion)
                case 2: mapa(reunion)
                case 4:
                    PuntosView(reunion: reunion, tiempoActual: reproductor.listo ? reproductor.tiempo : nil,
                               irA: { segundos in Task { await reproducir(desde: segundos) } },
                               alCambiar: { recarga += 1 })
                default:
                    PreguntasView(id: id) { segundos in Task { await reproducir(desde: segundos) } }
                }
                if reunion.tieneAudio {
                    BarraAudio(reproductor: reproductor, bajando: bajandoAudio) { Task { await reproducir(desde: 0) } }
                }
            } else if let error {
                ContentUnavailableView("No se pudo cargar", systemImage: "exclamationmark.triangle", description: Text(error))
            } else {
                Spacer(); ProgressView(); Spacer()
            }
        }
        .navigationTitle(reunion?.titulo ?? tituloInicial)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItemGroup(placement: .topBarTrailing) {
                if !textoCompleto.isEmpty {
                    ShareLink(item: textoCompleto, subject: Text(reunion?.titulo ?? ""),
                              message: Text("Transcripción y notas de la reunión")) {
                        Image(systemName: "square.and.arrow.up")
                    }
                }
                Menu {
                    Menu {
                        ForEach(FormatoExportar.allCases) { f in
                            if f != .audio || reunion?.tieneAudio == true {
                                Button { elegirFormato(f) } label: { Label(f.nombre, systemImage: f.icono) }
                            }
                        }
                    } label: { Label("Exportar", systemImage: "square.and.arrow.down") }
                    Button { UIPasteboard.general.string = textoCompleto } label: { Label("Copiar todo", systemImage: "doc.on.doc") }
                    ShareLink(item: promptParaClaude) { Label("Pasarle a Claude", systemImage: "sparkles") }
                    Divider()
                    Button { mostrarHablantes = true } label: { Label("Nombres de las personas", systemImage: "person.2") }
                    Button { mostrarPlantillas = true } label: { Label("Plantilla del resumen", systemImage: "list.bullet.rectangle") }
                    Button { palabraMal = ""; palabraBien = ""; corrigiendo = true } label: {
                        Label("Corregir una palabra", systemImage: "character.cursor.ibeam")
                    }
                    menuCliente
                    Button { mostrarEstadisticas = true } label: { Label("Estadísticas", systemImage: "chart.bar") }
                    if reunion?.tieneAudio == true {
                        Button(role: .destructive) { confirmarBorrarAudio = true } label: {
                            Label("Borrar el audio (queda el texto)", systemImage: "waveform.slash")
                        }
                    }
                    Button { Task { await reprocesar() } } label: { Label("Volver a transcribir", systemImage: "arrow.clockwise") }
                } label: {
                    if exportando { ProgressView() } else { Image(systemName: "ellipsis.circle") }
                }
                .disabled(textoCompleto.isEmpty || exportando)
            }
        }
        .sheet(isPresented: $mostrarHablantes) {
            if let reunion { HablantesView(reunion: reunion) { recarga += 1 } }
        }
        .sheet(isPresented: $mostrarPlantillas) {
            if let reunion { PlantillasView(reunion: reunion) { recarga += 1 } }
        }
        .sheet(item: $archivo) { a in
            HojaCompartir(elementos: [a.url]).ignoresSafeArea()
        }
        .confirmationDialog("¿Qué querés incluir?", isPresented: $preguntarQueIncluir, titleVisibility: .visible) {
            Button("Todo") { exportarElegido("resumen,mapa,transcripcion") }
            Button("Resumen y mapa mental") { exportarElegido("resumen,mapa") }
            Button("Solo la transcripción") { exportarElegido("transcripcion") }
            Button("Cancelar", role: .cancel) { formatoPendiente = nil }
        }
        .alert("Corregir una palabra", isPresented: $corrigiendo) {
            TextField("Dice…", text: $palabraMal).autocorrectionDisabled().textInputAutocapitalization(.never)
            TextField("Tiene que decir…", text: $palabraBien).autocorrectionDisabled()
            Button("Solo en esta reunión") { Task { await corregir(recordar: false) } }
            Button("Acá y en las próximas") { Task { await corregir(recordar: true) } }
            Button("Cancelar", role: .cancel) {}
        } message: {
            Text("Cambia la palabra en la transcripción, el resumen, el mapa y los puntos.")
        }
        .sheet(isPresented: $mostrarEstadisticas) {
            if let reunion { EstadisticasView(reunion: reunion) }
        }
        .confirmationDialog("¿Borrar el audio de esta reunión?", isPresented: $confirmarBorrarAudio, titleVisibility: .visible) {
            Button("Borrar el audio", role: .destructive) { Task { await borrarAudio() } }
            Button("Cancelar", role: .cancel) {}
        } message: {
            Text("La transcripción, el resumen y los puntos quedan. Ya no se va a poder escuchar ni volver a transcribir.")
        }
        .task(id: recarga) { await cargarHastaTerminar() }
        .onDisappear { reproductor.detener() }
    }

    /// Para guardar la reunión en la carpeta de un cliente
    private var menuCliente: some View {
        Menu {
            Button { Task { await asignar(nil) } } label: {
                Label("Sin cliente", systemImage: reunion?.clienteId == nil ? "checkmark" : "minus")
            }
            ForEach(clientes) { c in
                Button { Task { await asignar(c.id) } } label: {
                    if reunion?.clienteId == c.id { Label(c.nombre, systemImage: "checkmark") } else { Text(c.nombre) }
                }
            }
        } label: {
            Label(reunion?.cliente.map { "Cliente: \($0)" } ?? "Asignar a un cliente", systemImage: "folder")
        }
    }

    /// Texto listo para compartir con la app de Claude, con un pedido al principio.
    private var promptParaClaude: String {
        "Estas son la transcripción y las notas de una reunión con un cliente. "
            + "Ayudame con lo que te pida a continuación.\n\n" + textoCompleto
    }

    @ViewBuilder
    private func resumen(_ r: Reunion) -> some View {
        ScrollView {
            if !r.segmentos.isEmpty {
                HStack {
                    Button { mostrarPlantillas = true } label: {
                        Label(nombrePlantilla(r.plantilla), systemImage: "list.bullet.rectangle")
                            .font(.footnote)
                    }
                    .buttonStyle(.bordered)
                    if !r.listaHablantes.isEmpty {
                        Button { mostrarHablantes = true } label: {
                            Label("\(r.listaHablantes.count) personas", systemImage: "person.2").font(.footnote)
                        }
                        .buttonStyle(.bordered)
                    }
                    Spacer()
                }
                .padding(.horizontal)
            }
            if let md = r.resumen, !md.isEmpty {
                MarkdownView(texto: md).equatable().padding()
            } else {
                Text(r.estado.enProceso ? "El resumen aparece cuando el server termine." : "Esta reunión no tiene resumen.")
                    .foregroundStyle(.secondary).padding()
            }
        }
    }

    @ViewBuilder
    private func transcripcion(_ r: Reunion) -> some View {
        let filtrarPrecios = soloPrecios && !montos.isEmpty
        let visibles = r.segmentos.indices.filter { i in
            (!filtrarPrecios || montos[i] != nil)
                && (buscarEnTexto.isEmpty || r.segmentos[i].texto.localizedCaseInsensitiveContains(buscarEnTexto))
        }
        // se calcula una vez por dibujo (antes se recorría toda la transcripción por cada renglón)
        let sonando = reproductor.inicioSonando
        List(Array(visibles.enumerated()), id: \.element) { fila, i in
            let s = r.segmentos[i]
            VStack(alignment: .leading, spacing: 8) {
                Button {
                    Task { await reproducir(desde: s.inicio) }
                } label: {
                    VStack(alignment: .leading, spacing: 4) {
                        // El nombre aparece cuando cambia quién habla
                        if let h = s.hablante, fila == 0 || r.segmentos[visibles[fila - 1]].hablante != h {
                            Text(r.nombre(de: h))
                                .font(.caption.bold())
                                .foregroundStyle(ColoresHablantes.color(h))
                                .onTapGesture { mostrarHablantes = true }
                        }
                        HStack(alignment: .firstTextBaseline, spacing: 10) {
                            Text(Formato.marca(s.inicio))
                                .font(.caption.monospacedDigit())
                                .foregroundStyle(sonando == s.inicio ? Color.accentColor : .secondary)
                            textoConPrecios(sinMuletillas ? Formato.sinMuletillas(s.texto) : s.texto, montos[i] ?? [])
                                .foregroundStyle(.primary)
                        }
                    }
                }
                .buttonStyle(.plain)
                if let suyos = montos[i], r.tieneAudio { botonesDePrecio(suyos) }
            }
        }
        .listStyle(.plain)
        .overlay {
            if visibles.isEmpty && !buscarEnTexto.isEmpty {
                ContentUnavailableView("Sin resultados", systemImage: "magnifyingglass",
                                       description: Text("No encontré \"\(buscarEnTexto)\" en esta lista."))
            }
        }
        .safeAreaInset(edge: .top) {
            VStack(spacing: 4) {
                Toggle(isOn: $sinMuletillas) { Label("Sin muletillas", systemImage: "text.badge.minus").font(.footnote) }
                if !montos.isEmpty {
                    Toggle(isOn: $soloPrecios) {
                        Label("Solo los precios (\(montos.values.reduce(0) { $0 + $1.count }))", systemImage: "dollarsign.circle")
                            .font(.footnote)
                    }
                }
            }
            .padding(.horizontal)
            .padding(.vertical, 4)
            .background(.bar)
        }
        .searchable(text: $buscarEnTexto, placement: .navigationBarDrawer(displayMode: .automatic), prompt: "Buscar en la transcripción")
    }

    /// La frase con sus montos resaltados
    private func textoConPrecios(_ texto: String, _ suyos: [Monto]) -> Text {
        guard !suyos.isEmpty else { return Text(texto) }
        var t = AttributedString(texto)
        var desde = t.startIndex
        for m in suyos {
            // "Sin muletillas" puede haber cambiado también el monto ("two two hundred dollars")
            guard let r = t[desde...].range(of: m.texto)
                ?? t[desde...].range(of: Formato.sinMuletillas(m.texto)) else { continue }
            t[r].backgroundColor = .yellow.opacity(0.35)
            t[r].inlinePresentationIntent = .stronglyEmphasized
            desde = r.upperBound
        }
        return Text(t)
    }

    /// Un botón por monto: suena solo el pedacito donde se dice. Tocarlo de nuevo lo frena.
    private func botonesDePrecio(_ suyos: [Monto]) -> some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                ForEach(suyos) { m in
                    let suena = montoSonando == m && reproductor.finTramo != nil && reproductor.reproduciendo
                    Button { Task { await escuchar(m, suena: suena) } } label: {
                        Label(m.texto, systemImage: suena ? "stop.fill" : "play.fill").font(.footnote)
                    }
                    .buttonStyle(.bordered)
                    .tint(.orange)
                    .accessibilityLabel(suena ? "Frenar" : "Escuchar \(m.texto)")
                }
            }
        }
    }

    @ViewBuilder
    private func mapa(_ r: Reunion) -> some View {
        if let raiz = r.mapa {
            MapaMentalView(raiz: raiz)
        } else {
            ContentUnavailableView(
                "Sin mapa mental",
                systemImage: "point.3.connected.trianglepath.dotted",
                description: Text(r.estado.enProceso
                    ? "El mapa aparece cuando el server termine el resumen."
                    : "Elegí una plantilla de resumen (o la misma) y tocá Rehacer para armarlo.")
            )
        }
    }

    private func nombrePlantilla(_ id: String?) -> String {
        switch id ?? "reunion" {
        case "visita_obra": "Visita a obra"
        case "venta": "Venta / cotización"
        case "seguimiento": "Seguimiento de obra"
        case "nota_voz": "Nota de voz"
        case "entrevista": "Entrevista"
        case "clase": "Charla"
        case "personalizada": "Personalizada"
        case "reunion": "Reunión general"
        default: "Plantilla"
        }
    }

    private func elegirFormato(_ f: FormatoExportar) {
        if f.eligeContenido {
            formatoPendiente = f
            preguntarQueIncluir = true
        } else {
            Task { await exportar(f, incluir: "") }
        }
    }

    private func exportarElegido(_ incluir: String) {
        guard let f = formatoPendiente else { return }
        formatoPendiente = nil
        Task { await exportar(f, incluir: incluir) }
    }

    private func exportar(_ f: FormatoExportar, incluir: String) async {
        exportando = true
        defer { exportando = false }
        let titulo = (reunion?.titulo ?? "Reunión").replacingOccurrences(of: "/", with: "-")
        do {
            let api = try API(ajustes: ajustes)
            let url: URL
            switch f {
            case .audio:
                let bajado = try await api.bajarAudio(id)
                url = FileManager.default.temporaryDirectory.appending(path: "\(titulo).\(bajado.pathExtension)")
                try? FileManager.default.removeItem(at: url)
                try FileManager.default.copyItem(at: bajado, to: url)
            case .srt:
                url = try await api.bajarArchivo("api/reuniones/\(id)/srt", nombre: "\(titulo).srt")
            default:
                url = try await api.bajarArchivo(
                    "api/reuniones/\(id)/exportar",
                    consulta: [URLQueryItem(name: "formato", value: f.rawValue), URLQueryItem(name: "incluir", value: incluir)],
                    nombre: "\(titulo).\(f.rawValue)")
            }
            archivo = ArchivoCompartido(url: url)
        } catch {
            self.error = "No se pudo exportar: \(error.localizedDescription)"
        }
    }

    private func cargarHastaTerminar() async {
        repeat {
            await cargar()
            // también mientras el server saca los puntos clave de una reunión que ya estaba lista
            if reunion?.estado.enProceso != true && reunion?.puntosEstado != "pendiente" { break }
            try? await Task.sleep(for: .seconds(15))
        } while !Task.isCancelled
    }

    private func cargar() async {
        do {
            let api = try API(ajustes: ajustes)
            // los dos pedidos salen a la vez; si el server dice que nada cambió, no se baja ni se rearma nada
            async let datosNuevos = api.datosReunion(id)
            async let textoNuevo = api.textoCompleto(id)
            let datos = try await datosNuevos
            if datos != ultimosDatos || reunion == nil {
                let (nueva, precios) = try await Task.detached(priority: .userInitiated) {
                    // fuera del hilo de la pantalla
                    let r = try JSONDecoder().decode(Reunion.self, from: datos)
                    return (r, Montos.buscar(en: r.segmentos))
                }.value
                reunion = nueva
                montos = precios
                ultimosDatos = datos
                reproductor.tramos = nueva.segmentos.map { ($0.inicio, $0.fin) }
            }
            let texto = try await textoNuevo
            if texto != textoCompleto { textoCompleto = texto }
            error = nil
            if !clientesCargados, let lista = try? await api.clientes() {
                clientes = lista
                clientesCargados = true
            }
            if let segundos = saltarA, !yaSalto {
                yaSalto = true
                pestana = 1
                await reproducir(desde: segundos)
            }
        } catch {
            self.error = error.localizedDescription
        }
    }

    private func reproducir(desde segundos: Double) async {
        guard await prepararAudio() else { return }
        reproductor.ir(a: segundos)
        reproductor.reproducir()
    }

    private func escuchar(_ m: Monto, suena: Bool) async {
        if suena { return reproductor.pausar() }
        montoSonando = m
        guard await prepararAudio(), montoSonando == m else { return }
        reproductor.reproducirTramo(desde: m.desde, hasta: m.hasta)
    }

    /// Baja el audio la primera vez. Devuelve si ya se puede escuchar.
    private func prepararAudio() async -> Bool {
        if !reproductor.listo {
            guard reunion?.tieneAudio == true else { return false }
            bajandoAudio = true
            defer { bajandoAudio = false }
            do {
                let archivo = try await API(ajustes: ajustes).bajarAudio(id)
                try reproductor.cargar(archivo)
            } catch {
                self.error = "No se pudo reproducir: \(error.localizedDescription)"
                return false
            }
        }
        return true
    }

    private func corregir(recordar: Bool) async {
        let mal = palabraMal.trimmingCharacters(in: .whitespaces)
        guard !mal.isEmpty else { return }
        do {
            let cambios = try await API(ajustes: ajustes).corregir(
                id, buscar: mal, por: palabraBien.trimmingCharacters(in: .whitespaces), recordar: recordar)
            await cargar()
            error = cambios == 0 ? "No encontré \"\(mal)\" en esta reunión." : nil
        } catch { self.error = error.localizedDescription }
    }

    private func borrarAudio() async {
        do {
            try await API(ajustes: ajustes).borrarAudio(id)
            reproductor.detener()
            await cargar()
        } catch { self.error = error.localizedDescription }
    }

    private func asignar(_ cliente: Int?) async {
        do {
            try await API(ajustes: ajustes).asignarCliente(id, cliente: cliente)
            await cargar()
        } catch { self.error = error.localizedDescription }
    }

    private func reprocesar() async {
        do {
            try await API(ajustes: ajustes).reprocesar(id)
            await cargarHastaTerminar()
        } catch { self.error = error.localizedDescription }
    }
}

/// La barra del reproductor, aparte del resto de la pantalla: es lo único que se redibuja dos veces por
/// segundo mientras suena (antes se redibujaba la reunión entera, con toda la transcripción).
private struct BarraAudio: View {
    let reproductor: Reproductor
    let bajando: Bool
    let empezar: () -> Void

    var body: some View {
        HStack(spacing: 14) {
            Button {
                if reproductor.listo { reproductor.alternar() } else { empezar() }
            } label: {
                if bajando { ProgressView() } else {
                    Image(systemName: reproductor.reproduciendo ? "pause.fill" : "play.fill").font(.title2)
                }
            }
            Button { reproductor.saltar(-15) } label: { Image(systemName: "gobackward.15") }.disabled(!reproductor.listo)
            Button { reproductor.saltar(15) } label: { Image(systemName: "goforward.15") }.disabled(!reproductor.listo)
            Text(Formato.marca(reproductor.tiempo)).font(.caption.monospacedDigit())
            Slider(value: Binding(get: { reproductor.tiempo }, set: { reproductor.ir(a: $0) }),
                   in: 0 ... max(reproductor.duracion, 1))
                .disabled(!reproductor.listo)
            Button { reproductor.cambiarVelocidad() } label: {
                Text(reproductor.textoVelocidad).font(.caption.monospacedDigit().bold())
            }
            Button { reproductor.saltarSilencios.toggle() } label: {
                Image(systemName: reproductor.saltarSilencios ? "forward.end.circle.fill" : "forward.end.circle")
            }
            .accessibilityLabel("Saltar silencios")
        }
        .padding()
        .background(.bar)
    }
}
