import AVFoundation
import SwiftUI
import UIKit

/// Graba con el micrófono del iPhone y manda el audio al server.
/// Sigue grabando con la pantalla bloqueada. Mientras graba se pueden marcar momentos, escribir notas
/// y sacar fotos (pizarrón, etiquetas de materiales, medidas), cada cosa con su minuto.
struct GrabadoraView: View {
    /// Si se abrió desde el atajo "Grabar reunión": empieza a grabar sin tocar nada
    var empezarYa = false
    /// archivo, título, momentos marcados, notas y fotos (JPEG y minuto) de la grabación
    let alTerminar: (URL, String?, [Marca], String, [(Data, Double?)]) -> Void

    @Environment(\.dismiss) private var cerrar
    @State private var grabador: AVAudioRecorder?
    @State private var grabando = false
    @State private var pausado = false
    @State private var segundos = 0.0
    @State private var titulo = ""
    @State private var archivo: URL?
    @State private var error: String?
    @State private var reloj: Timer?
    @State private var marcas: [Marca] = []
    @State private var notas = ""
    @State private var fotos: [(Data, Double?)] = []
    @State private var mostrarCamara = false
    @State private var segFoto: Double?

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(spacing: 24) {
                    TextField("Título (opcional), por ejemplo: Visita cliente Pérez", text: $titulo)
                        .textFieldStyle(.roundedBorder)
                        .padding(.horizontal)

                    Text(Formato.marca(segundos))
                        .font(.system(size: 56, weight: .light).monospacedDigit())
                    if pausado { Text("En pausa").font(.footnote).foregroundStyle(.orange) }

                    HStack(spacing: 36) {
                        if grabador != nil {
                            Button { alternarPausa() } label: {
                                Image(systemName: pausado ? "play.circle" : "pause.circle").font(.system(size: 52))
                            }
                        }
                        Button {
                            grabador != nil ? detener() : empezar()
                        } label: {
                            Image(systemName: grabador != nil ? "stop.circle.fill" : "record.circle")
                                .font(.system(size: 88))
                                .foregroundStyle(.red)
                        }
                    }

                    if grabador != nil { botonesDuranteGrabacion }
                    if grabador != nil || archivo != nil { campos }

                    if let error { Text(error).foregroundStyle(.red).font(.footnote).padding(.horizontal) }

                    if archivo != nil && grabador == nil {
                        Button("Enviar al server para transcribir") {
                            if let archivo { alTerminar(archivo, titulo.isEmpty ? nil : titulo, marcas, notas, fotos) }
                            cerrar()
                        }
                        .buttonStyle(.borderedProminent)
                    }
                }
                .padding(.top, 30)
                .padding(.bottom, 20)
            }
            .navigationTitle("Grabar")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cerrar") { detener(); cerrar() }
                }
            }
            .interactiveDismissDisabled(grabador != nil || archivo != nil)
            .fullScreenCover(isPresented: $mostrarCamara) {
                CamaraView { imagen in
                    if let jpeg = imagen.jpegParaSubir() { fotos.append((jpeg, segFoto)) }
                }
                .ignoresSafeArea()
            }
            .onAppear { if empezarYa && grabador == nil && archivo == nil { empezar() } }
        }
    }

    private var botonesDuranteGrabacion: some View {
        HStack(spacing: 12) {
            Button {
                marcas.append(Marca(seg: (tiempoActual * 10).rounded() / 10, nota: ""))
                UIImpactFeedbackGenerator(style: .medium).impactOccurred()
            } label: {
                Label(marcas.isEmpty ? "Marcar momento" : "Marcar (\(marcas.count))", systemImage: "flag.fill")
            }
            .buttonStyle(.bordered)
            if CamaraView.disponible {
                Button {
                    segFoto = (tiempoActual * 10).rounded() / 10
                    mostrarCamara = true
                } label: {
                    Label(fotos.isEmpty ? "Foto" : "Foto (\(fotos.count))", systemImage: "camera.fill")
                }
                .buttonStyle(.bordered)
            }
        }
    }

    @ViewBuilder
    private var campos: some View {
        if let ultima = marcas.indices.last {
            TextField("Nota para la marca de \(Formato.marca(marcas[ultima].seg)) (opcional)", text: $marcas[ultima].nota)
                .textFieldStyle(.roundedBorder)
                .padding(.horizontal)
        }
        TextField("Notas: medidas, nombres, lo que no quieras olvidar", text: $notas, axis: .vertical)
            .lineLimit(2 ... 5)
            .textFieldStyle(.roundedBorder)
            .padding(.horizontal)
        if !fotos.isEmpty {
            ScrollView(.horizontal) {
                HStack {
                    ForEach(fotos.indices, id: \.self) { i in
                        if let imagen = UIImage(data: fotos[i].0) {
                            Image(uiImage: imagen).resizable().scaledToFill()
                                .frame(width: 70, height: 70).clipShape(RoundedRectangle(cornerRadius: 8))
                        }
                    }
                }
                .padding(.horizontal)
            }
        }
    }

    private var tiempoActual: Double { grabador?.currentTime ?? segundos }

    private func empezar() {
        Task {
            guard await AVAudioApplication.requestRecordPermission() else {
                error = "Sin permiso de micrófono. Activalo en Ajustes > Transcribir."
                return
            }
            do {
                let sesion = AVAudioSession.sharedInstance()
                try sesion.setCategory(.playAndRecord, mode: .default, options: [.defaultToSpeaker, .allowBluetoothHFP])
                try sesion.setActive(true)
                // En Documentos y no en temporales: si la app se cierra de golpe, la grabación no se pierde
                let carpeta = URL.documentsDirectory.appending(path: "Grabaciones")
                try FileManager.default.createDirectory(at: carpeta, withIntermediateDirectories: true)
                let destino = carpeta.appending(path: "grabacion-\(Int(Date().timeIntervalSince1970)).m4a")
                let formato: [String: Any] = [
                    AVFormatIDKey: kAudioFormatMPEG4AAC,
                    AVSampleRateKey: 16000,
                    AVNumberOfChannelsKey: 1,
                    AVEncoderAudioQualityKey: AVAudioQuality.medium.rawValue,
                ]
                let g = try AVAudioRecorder(url: destino, settings: formato)
                g.record()
                grabador = g
                grabando = true
                pausado = false
                archivo = destino
                segundos = 0
                marcas = []
                fotos = []
                error = nil
                UIApplication.shared.isIdleTimerDisabled = true
                // el reloj lee el tiempo del grabador: sigue bien aunque la pantalla se haya bloqueado
                reloj = Timer.scheduledTimer(withTimeInterval: 0.5, repeats: true) { _ in
                    if let g = grabador, g.isRecording { segundos = g.currentTime }
                }
            } catch {
                self.error = "No se pudo grabar: \(error.localizedDescription)"
            }
        }
    }

    private func alternarPausa() {
        guard let g = grabador else { return }
        if pausado { g.record() } else { g.pause() }
        pausado.toggle()
    }

    private func detener() {
        grabador?.stop()
        reloj?.invalidate()
        UIApplication.shared.isIdleTimerDisabled = false
        grabador = nil
        grabando = false
        pausado = false
    }
}
