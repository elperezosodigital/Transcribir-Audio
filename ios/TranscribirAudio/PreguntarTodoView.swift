import SwiftUI

/// Preguntas sobre todas las grabaciones juntas ("¿qué azulejo eligió Kamal?").
/// Responde la IA del server, buscando primero las reuniones que hablan del tema.
struct PreguntarTodoView: View {
    @Environment(Ajustes.self) private var ajustes
    @State private var preguntas: [PreguntaGeneral] = []
    @State private var texto = ""
    @State private var error: String?
    @State private var enviando = false

    private let sugerencias = [
        "¿Qué materiales eligió cada cliente?",
        "¿A quién le prometí mandar una cotización?",
        "¿Qué medidas tengo del baño de Naveen?",
        "¿Qué clientes hablaron de presupuesto?",
    ]

    var body: some View {
        VStack(spacing: 0) {
            ScrollViewReader { lector in
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 14) {
                        if preguntas.isEmpty { vacio }
                        ForEach(preguntas) { p in burbuja(p).id(p.id) }
                        if let error { Text(error).font(.footnote).foregroundStyle(.orange) }
                        if !preguntas.isEmpty && !preguntas.contains(where: \.pendiente) {
                            Button("Borrar la charla", role: .destructive) { Task { await borrar() } }
                                .font(.footnote).frame(maxWidth: .infinity)
                        }
                    }
                    .padding()
                }
                .onChange(of: preguntas.count) {
                    if let ultima = preguntas.last { withAnimation { lector.scrollTo(ultima.id, anchor: .bottom) } }
                }
            }
            HStack(alignment: .bottom) {
                TextField("Preguntá sobre todas tus grabaciones", text: $texto, axis: .vertical)
                    .lineLimit(1 ... 4)
                    .textFieldStyle(.roundedBorder)
                Button { Task { await preguntar(texto) } } label: { Image(systemName: "arrow.up.circle.fill").font(.title) }
                    .disabled(texto.trimmingCharacters(in: .whitespaces).isEmpty || enviando)
            }
            .padding()
            .background(.bar)
        }
        .navigationTitle("Preguntar a todo")
        .navigationBarTitleDisplayMode(.inline)
        .task { await cargarMientrasPiensa() }
    }

    private var vacio: some View {
        VStack(alignment: .leading, spacing: 10) {
            Label("Preguntale a todas tus grabaciones juntas", systemImage: "sparkles").font(.headline)
            Text("La IA de tu server busca las reuniones que hablan del tema y responde diciendo de cuál sale cada cosa. Tarda unos minutos.")
                .font(.footnote).foregroundStyle(.secondary)
            ForEach(sugerencias, id: \.self) { s in
                Button(s) { Task { await preguntar(s) } }.buttonStyle(.bordered).font(.footnote)
            }
        }
    }

    @ViewBuilder
    private func burbuja(_ p: PreguntaGeneral) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(p.pregunta)
                .padding(10)
                .background(Color.accentColor.opacity(0.15), in: RoundedRectangle(cornerRadius: 12))
                .frame(maxWidth: .infinity, alignment: .trailing)
            if p.pendiente {
                Label("Buscando en tus grabaciones…", systemImage: "hourglass").font(.footnote).foregroundStyle(.secondary)
            } else if let r = p.respuesta {
                Text(LocalizedStringKey(r)).textSelection(.enabled)
                if !p.fuentes.isEmpty {
                    VStack(alignment: .leading, spacing: 4) {
                        Text("Sale de:").font(.caption).foregroundStyle(.secondary)
                        ForEach(p.fuentes, id: \.self) { f in
                            NavigationLink {
                                DetalleView(id: f.id, tituloInicial: f.titulo, saltarA: f.inicio)
                            } label: {
                                Label(f.inicio.map { "\(f.titulo) · \(Formato.marca($0))" } ?? f.titulo, systemImage: "waveform")
                                    .font(.caption)
                            }
                        }
                    }
                }
            }
        }
    }

    private func cargarMientrasPiensa() async {
        repeat {
            do {
                preguntas = try await API(ajustes: ajustes).preguntasGenerales()
                error = nil
            } catch { self.error = error.localizedDescription }
            if !preguntas.contains(where: \.pendiente) { break }
            try? await Task.sleep(for: .seconds(8))
        } while !Task.isCancelled
    }

    private func preguntar(_ pregunta: String) async {
        let limpia = pregunta.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !limpia.isEmpty else { return }
        enviando = true
        defer { enviando = false }
        do {
            try await API(ajustes: ajustes).preguntarEnTodo(limpia)
            texto = ""
            await cargarMientrasPiensa()
        } catch { self.error = error.localizedDescription }
    }

    private func borrar() async {
        do {
            try await API(ajustes: ajustes).borrarPreguntasGenerales()
            preguntas = []
        } catch { self.error = error.localizedDescription }
    }
}
