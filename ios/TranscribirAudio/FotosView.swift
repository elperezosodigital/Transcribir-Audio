import PhotosUI
import SwiftUI

/// Las fotos de una reunión (pizarrón, etiquetas de materiales, medidas), cada una con su minuto.
/// Tocar una la agranda; el minuto hace sonar ese momento de la grabación.
struct FotosSeccion: View {
    let reunion: Reunion
    var tiempoActual: Double?
    var irA: (Double) -> Void = { _ in }
    var alCambiar: () -> Void = {}

    @Environment(Ajustes.self) private var ajustes
    @State private var imagenes: [Int: UIImage] = [:]
    @State private var elegidas: [PhotosPickerItem] = []
    @State private var abierta: FotoReunion?
    @State private var mostrarCamara = false
    @State private var subiendo = false
    @State private var error: String?

    private var fotos: [FotoReunion] { reunion.fotos ?? [] }

    var body: some View {
        Section {
            if !fotos.isEmpty {
                ScrollView(.horizontal) {
                    HStack(spacing: 10) {
                        ForEach(fotos) { f in miniatura(f) }
                    }
                }
            }
            HStack {
                PhotosPicker(selection: $elegidas, maxSelectionCount: 10, matching: .images) {
                    Label("Agregar de Fotos", systemImage: "photo.on.rectangle")
                }
                if CamaraView.disponible {
                    Spacer()
                    Button { mostrarCamara = true } label: { Label("Cámara", systemImage: "camera") }
                        .buttonStyle(.borderless)
                }
                if subiendo { Spacer(); ProgressView() }
            }
            if let error { Text(error).font(.footnote).foregroundStyle(.orange) }
        } header: {
            Text("Fotos")
        } footer: {
            if fotos.isEmpty {
                Text("Fotos del pizarrón, de etiquetas de materiales o de medidas. Si la grabación está sonando, la foto queda en ese minuto.")
            }
        }
        .onChange(of: elegidas) { _, nuevas in
            guard !nuevas.isEmpty else { return }
            Task { await subir(nuevas) }
        }
        .task(id: fotos.map(\.id)) { await cargarMiniaturas() }
        .fullScreenCover(item: $abierta) { f in visor(f) }
        .fullScreenCover(isPresented: $mostrarCamara) {
            CamaraView { imagen in
                if let jpeg = imagen.jpegParaSubir() { Task { await subirDatos([jpeg]) } }
            }
            .ignoresSafeArea()
        }
    }

    private func miniatura(_ f: FotoReunion) -> some View {
        VStack(spacing: 4) {
            Button { abierta = f } label: {
                Group {
                    if let imagen = imagenes[f.id] {
                        Image(uiImage: imagen).resizable().scaledToFill()
                    } else {
                        Color.secondary.opacity(0.2).overlay(ProgressView())
                    }
                }
                .frame(width: 90, height: 90)
                .clipShape(RoundedRectangle(cornerRadius: 8))
            }
            .buttonStyle(.plain)
            .contextMenu {
                Button(role: .destructive) { Task { await borrar(f) } } label: { Label("Borrar foto", systemImage: "trash") }
            }
            if let seg = f.seg {
                Button(Formato.marca(seg)) { irA(seg) }.font(.caption2.monospacedDigit()).buttonStyle(.borderless)
            }
        }
    }

    private func visor(_ f: FotoReunion) -> some View {
        NavigationStack {
            Group {
                if let imagen = imagenes[f.id] {
                    Image(uiImage: imagen).resizable().scaledToFit()
                } else { ProgressView() }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(.black)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) { Button("Listo") { abierta = nil } }
                if let imagen = imagenes[f.id] {
                    ToolbarItem(placement: .topBarLeading) {
                        ShareLink(item: Image(uiImage: imagen), preview: SharePreview("Foto", image: Image(uiImage: imagen)))
                    }
                }
            }
        }
    }

    /// Fotos ya bajadas en esta sesión de la app: al volver a abrir la reunión no se bajan otra vez.
    private static let memoria: NSCache<NSNumber, UIImage> = {
        let c = NSCache<NSNumber, UIImage>()
        c.countLimit = 60
        return c
    }()

    private func cargarMiniaturas() async {
        guard let api = try? API(ajustes: ajustes) else { return }
        for f in fotos where imagenes[f.id] == nil {
            if let guardada = Self.memoria.object(forKey: NSNumber(value: f.id)) {
                imagenes[f.id] = guardada
            } else if let datos = try? await api.foto(f.id), let imagen = UIImage(data: datos) {
                Self.memoria.setObject(imagen, forKey: NSNumber(value: f.id))
                imagenes[f.id] = imagen
            }
        }
    }

    private func subir(_ items: [PhotosPickerItem]) async {
        var datos: [Data] = []
        for item in items {
            if let d = try? await item.loadTransferable(type: Data.self), let imagen = UIImage(data: d),
               let jpeg = imagen.jpegParaSubir() {
                datos.append(jpeg)
            }
        }
        elegidas = []
        await subirDatos(datos)
    }

    private func subirDatos(_ fotos: [Data]) async {
        guard !fotos.isEmpty else { return }
        subiendo = true
        defer { subiendo = false }
        do {
            let api = try API(ajustes: ajustes)
            let seg = tiempoActual.map { ($0 * 10).rounded() / 10 }
            for jpeg in fotos { try await api.subirFoto(reunion.id, jpeg: jpeg, seg: seg) }
            error = nil
            alCambiar()
        } catch { self.error = error.localizedDescription }
    }

    private func borrar(_ f: FotoReunion) async {
        do {
            try await API(ajustes: ajustes).borrarFoto(f.id)
            imagenes[f.id] = nil
            alCambiar()
        } catch { self.error = error.localizedDescription }
    }
}
