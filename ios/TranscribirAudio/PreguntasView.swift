import SwiftUI

/// Preguntarle cosas a la grabación. Responde el modelo de IA del server, usando la transcripción.
struct PreguntasView: View {
    let id: Int
    /// Para que tocar una hora [12:34] de la respuesta haga saltar el audio ahí
    var irA: (Double) -> Void = { _ in }

    @Environment(Ajustes.self) private var ajustes
    @State private var preguntas: [PreguntaIA] = []
    @State private var texto = ""
    @State private var error: String?
    @State private var enviando = false
    @FocusState private var escribiendo: Bool

    private let sugerencias = [
        "¿Qué tareas quedaron y quién las hace?",
        "¿Qué montos, medidas y fechas se mencionaron?",
        "¿Qué le preocupa al cliente?",
        "Escribí un mail de seguimiento para el cliente",
        "¿Qué quedó sin resolver?",
    ]

    var body: some View {
        VStack(spacing: 0) {
            ScrollViewReader { lector in
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 14) {
                        if preguntas.isEmpty {
                            vacio
                        }
                        ForEach(preguntas) { p in
                            burbuja(p).id(p.id)
                        }
                        if let error {
                            Text(error).font(.footnote).foregroundStyle(.orange)
                        }
                        if !preguntas.isEmpty && !preguntas.contains(where: \.pendiente) {
                            Button("Borrar la charla", role: .destructive) { Task { await borrar() } }
                                .font(.footnote)
                                .frame(maxWidth: .infinity)
                        }
                    }
                    .padding()
                }
                .onChange(of: preguntas.count) {
                    if let ultima = preguntas.last { withAnimation { lector.scrollTo(ultima.id, anchor: .bottom) } }
                }
            }
            barraEscribir
        }
        .task { await cargarMientrasPiensa() }
    }

    private var vacio: some View {
        VStack(alignment: .leading, spacing: 10) {
            Label("Preguntale lo que quieras a esta grabación", systemImage: "sparkles")
                .font(.headline)
            Text("Responde la IA de tu server leyendo la transcripción. La primera pregunta puede tardar unos minutos; las siguientes salen más rápido.")
                .font(.footnote).foregroundStyle(.secondary)
            ForEach(sugerencias, id: \.self) { s in
                Button { Task { await enviar(s) } } label: {
                    Text(s).font(.subheadline).multilineTextAlignment(.leading)
                        .padding(.horizontal, 12).padding(.vertical, 8)
                        .background(Color.accentColor.opacity(0.12), in: Capsule())
                }
                .buttonStyle(.plain)
            }
        }
    }

    private func burbuja(_ p: PreguntaIA) -> some View {
        VStack(alignment: .leading, spacing: 10) {
        HStack {
            Spacer(minLength: 40)
            Text(p.pregunta)
                .padding(10)
                .foregroundStyle(.white)
                .background(Color.accentColor, in: RoundedRectangle(cornerRadius: 14))
        }
        HStack(alignment: .top) {
            if p.pendiente {
                HStack(spacing: 8) {
                    ProgressView()
                    Text(p.estado == "pensando" ? "Pensando…" : "En espera…").foregroundStyle(.secondary)
                }
                .padding(10)
                .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 14))
            } else {
                VStack(alignment: .leading, spacing: 8) {
                    MarkdownView(texto: p.respuesta ?? "")
                    let horas = marcas(en: p.respuesta ?? "")
                    if !horas.isEmpty {
                        ScrollView(.horizontal, showsIndicators: false) {
                            HStack {
                                ForEach(horas, id: \.self) { h in
                                    Button { irA(h) } label: {
                                        Label(Formato.marca(h), systemImage: "play.circle").font(.caption)
                                    }
                                    .buttonStyle(.bordered)
                                }
                            }
                        }
                    }
                }
                .padding(10)
                .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 14))
                .foregroundStyle(p.estado == "error" ? Color.orange : Color.primary)
            }
            Spacer(minLength: 20)
        }
        }
    }

    private var barraEscribir: some View {
        HStack(alignment: .bottom, spacing: 8) {
            TextField("Preguntá algo sobre la reunión", text: $texto, axis: .vertical)
                .lineLimit(1 ... 5)
                .textFieldStyle(.roundedBorder)
                .focused($escribiendo)
                .submitLabel(.send)
                .onSubmit { Task { await enviar(texto) } }
            Button {
                Task { await enviar(texto) }
            } label: {
                Image(systemName: "arrow.up.circle.fill").font(.title)
            }
            .disabled(texto.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || enviando)
        }
        .padding(10)
        .background(.bar)
    }

    /// Saca las horas tipo [12:34] o [1:02:03] de la respuesta, en segundos.
    private func marcas(en texto: String) -> [Double] {
        var vistas: [Double] = []
        let patron = #/\[(\d{1,2}):(\d{2})(?::(\d{2}))?\]/#
        for m in texto.matches(of: patron) {
            let a = Double(m.output.1) ?? 0, b = Double(m.output.2) ?? 0
            let segundos: Double
            if let c = m.output.3, let s = Double(c) { segundos = a * 3600 + b * 60 + s } else { segundos = a * 60 + b }
            if !vistas.contains(segundos) { vistas.append(segundos) }
        }
        return Array(vistas.prefix(6))
    }

    private func enviar(_ pregunta: String) async {
        let limpia = pregunta.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !limpia.isEmpty else { return }
        enviando = true
        defer { enviando = false }
        do {
            try await API(ajustes: ajustes).preguntar(id, limpia)
            texto = ""
            escribiendo = false
            await cargarMientrasPiensa()
        } catch { self.error = error.localizedDescription }
    }

    private func cargar() async {
        do {
            preguntas = try await API(ajustes: ajustes).preguntas(id)
            error = nil
        } catch { self.error = error.localizedDescription }
    }

    /// Consulta cada 5 segundos mientras haya alguna pregunta sin responder.
    private func cargarMientrasPiensa() async {
        repeat {
            await cargar()
            if !preguntas.contains(where: \.pendiente) { break }
            try? await Task.sleep(for: .seconds(5))
        } while !Task.isCancelled
    }

    private func borrar() async {
        do {
            try await API(ajustes: ajustes).borrarPreguntas(id)
            await cargar()
        } catch { self.error = error.localizedDescription }
    }
}
