import SwiftUI
import UIKit

struct DetalleView: View {
    let id: Int
    let tituloInicial: String

    @Environment(Ajustes.self) private var ajustes
    @State private var reunion: Reunion?
    @State private var textoCompleto = ""
    @State private var pestana = 0
    @State private var error: String?
    @State private var reproductor = Reproductor()
    @State private var bajandoAudio = false
    @State private var buscarEnTexto = ""

    var body: some View {
        VStack(spacing: 0) {
            Picker("", selection: $pestana) {
                Text("Resumen").tag(0)
                Text("Transcripción").tag(1)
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
                if pestana == 0 { resumen(reunion) } else { transcripcion(reunion) }
                if reunion.tieneAudio { barraAudio }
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
                    Button { UIPasteboard.general.string = textoCompleto } label: { Label("Copiar todo", systemImage: "doc.on.doc") }
                    ShareLink(item: promptParaClaude) { Label("Pasarle a Claude", systemImage: "sparkles") }
                    Button { Task { await reprocesar() } } label: { Label("Volver a transcribir", systemImage: "arrow.clockwise") }
                } label: { Image(systemName: "ellipsis.circle") }
                .disabled(textoCompleto.isEmpty)
            }
        }
        .task { await cargarHastaTerminar() }
        .onDisappear { reproductor.detener() }
    }

    /// Texto listo para compartir con la app de Claude, con un pedido al principio.
    private var promptParaClaude: String {
        "Estas son la transcripción y las notas de una reunión con un cliente. "
            + "Ayudame con lo que te pida a continuación.\n\n" + textoCompleto
    }

    @ViewBuilder
    private func resumen(_ r: Reunion) -> some View {
        ScrollView {
            if let md = r.resumen, !md.isEmpty {
                MarkdownView(texto: md).padding()
            } else {
                Text(r.estado.enProceso ? "El resumen aparece cuando el server termine." : "Esta reunión no tiene resumen.")
                    .foregroundStyle(.secondary).padding()
            }
        }
    }

    @ViewBuilder
    private func transcripcion(_ r: Reunion) -> some View {
        let segmentos = buscarEnTexto.isEmpty ? r.segmentos
            : r.segmentos.filter { $0.texto.localizedCaseInsensitiveContains(buscarEnTexto) }
        List(segmentos) { s in
            Button {
                Task { await reproducir(desde: s.inicio) }
            } label: {
                HStack(alignment: .firstTextBaseline, spacing: 10) {
                    Text(Formato.marca(s.inicio))
                        .font(.caption.monospacedDigit())
                        .foregroundStyle(reproductor.segmentoActual(en: r.segmentos)?.inicio == s.inicio ? Color.accentColor : .secondary)
                    Text(s.texto).foregroundStyle(.primary)
                }
            }
            .buttonStyle(.plain)
        }
        .listStyle(.plain)
        .searchable(text: $buscarEnTexto, placement: .navigationBarDrawer(displayMode: .automatic), prompt: "Buscar en la transcripción")
    }

    private var barraAudio: some View {
        HStack(spacing: 14) {
            Button {
                if reproductor.listo { reproductor.alternar() } else { Task { await reproducir(desde: 0) } }
            } label: {
                if bajandoAudio { ProgressView() } else {
                    Image(systemName: reproductor.reproduciendo ? "pause.fill" : "play.fill").font(.title2)
                }
            }
            Button { reproductor.saltar(-15) } label: { Image(systemName: "gobackward.15") }.disabled(!reproductor.listo)
            Button { reproductor.saltar(15) } label: { Image(systemName: "goforward.15") }.disabled(!reproductor.listo)
            Text(Formato.marca(reproductor.tiempo)).font(.caption.monospacedDigit())
            Slider(value: Binding(get: { reproductor.tiempo }, set: { reproductor.ir(a: $0) }),
                   in: 0 ... max(reproductor.duracion, 1))
                .disabled(!reproductor.listo)
        }
        .padding()
        .background(.bar)
    }

    private func cargarHastaTerminar() async {
        repeat {
            await cargar()
            if reunion?.estado.enProceso != true { break }
            try? await Task.sleep(for: .seconds(15))
        } while !Task.isCancelled
    }

    private func cargar() async {
        do {
            let api = try API(ajustes: ajustes)
            reunion = try await api.reunion(id)
            textoCompleto = try await api.textoCompleto(id)
            error = nil
        } catch {
            self.error = error.localizedDescription
        }
    }

    private func reproducir(desde segundos: Double) async {
        if !reproductor.listo {
            guard reunion?.tieneAudio == true else { return }
            bajandoAudio = true
            defer { bajandoAudio = false }
            do {
                let archivo = try await API(ajustes: ajustes).bajarAudio(id)
                try reproductor.cargar(archivo)
            } catch {
                self.error = "No se pudo reproducir: \(error.localizedDescription)"
                return
            }
        }
        reproductor.ir(a: segundos)
        reproductor.reproducir()
    }

    private func reprocesar() async {
        do {
            try await API(ajustes: ajustes).reprocesar(id)
            await cargarHastaTerminar()
        } catch { self.error = error.localizedDescription }
    }
}
