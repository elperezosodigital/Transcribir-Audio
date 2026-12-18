import AVFoundation
import SwiftUI
import UIKit

/// Graba con el micrófono del iPhone y manda el audio al server.
struct GrabadoraView: View {
    /// archivo, título, momentos marcados y notas escritas mientras se grababa
    let alTerminar: (URL, String?, [Marca], String) -> Void

    @Environment(\.dismiss) private var cerrar
    @State private var grabador: AVAudioRecorder?
    @State private var segundos = 0
    @State private var titulo = ""
    @State private var archivo: URL?
    @State private var error: String?
    @State private var reloj: Timer?
    @State private var marcas: [Marca] = []
    @State private var notas = ""

    private var grabando: Bool { grabador?.isRecording == true }

    var body: some View {
        NavigationStack {
            VStack(spacing: 28) {
                TextField("Título (opcional), por ejemplo: Visita cliente Pérez", text: $titulo)
                    .textFieldStyle(.roundedBorder)
                    .padding(.horizontal)

                Text(Formato.marca(Double(segundos)))
                    .font(.system(size: 56, weight: .light).monospacedDigit())

                Button {
                    grabando ? detener() : empezar()
                } label: {
                    Image(systemName: grabando ? "stop.circle.fill" : "record.circle")
                        .font(.system(size: 88))
                        .foregroundStyle(.red)
                }

                if grabando {
                    Button {
                        marcas.append(Marca(seg: (Double(grabador?.currentTime ?? Double(segundos)) * 10).rounded() / 10, nota: ""))
                        UIImpactFeedbackGenerator(style: .medium).impactOccurred()
                    } label: {
                        Label(marcas.isEmpty ? "Marcar este momento" : "Marcar este momento (\(marcas.count))", systemImage: "flag.fill")
                    }
                    .buttonStyle(.bordered)
                }

                if grabando || archivo != nil {
                    if let ultima = marcas.indices.last {
                        TextField("Nota para la marca de \(Formato.marca(marcas[ultima].seg)) (opcional)", text: $marcas[ultima].nota)
                            .textFieldStyle(.roundedBorder)
                            .padding(.horizontal)
                    }
                    TextField("Notas: medidas, nombres, lo que no quieras olvidar", text: $notas, axis: .vertical)
                        .lineLimit(2 ... 5)
                        .textFieldStyle(.roundedBorder)
                        .padding(.horizontal)
                }

                if let error { Text(error).foregroundStyle(.red).font(.footnote) }

                if archivo != nil && !grabando {
                    Button("Enviar al server para transcribir") {
                        if let archivo { alTerminar(archivo, titulo.isEmpty ? nil : titulo, marcas, notas) }
                        cerrar()
                    }
                    .buttonStyle(.borderedProminent)
                }
                Spacer()
            }
            .padding(.top, 30)
            .navigationTitle("Grabar")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cerrar") { detener(); cerrar() }
                }
            }
            .interactiveDismissDisabled(grabando)
        }
    }

    private func empezar() {
        Task {
            guard await AVAudioApplication.requestRecordPermission() else {
                error = "Sin permiso de micrófono. Activalo en Ajustes > Transcribir Audio."
                return
            }
            do {
                let sesion = AVAudioSession.sharedInstance()
                try sesion.setCategory(.playAndRecord, mode: .default, options: [.defaultToSpeaker, .allowBluetoothHFP])
                try sesion.setActive(true)
                let destino = FileManager.default.temporaryDirectory
                    .appending(path: "grabacion-\(Int(Date().timeIntervalSince1970)).m4a")
                let formato: [String: Any] = [
                    AVFormatIDKey: kAudioFormatMPEG4AAC,
                    AVSampleRateKey: 16000,
                    AVNumberOfChannelsKey: 1,
                    AVEncoderAudioQualityKey: AVAudioQuality.medium.rawValue,
                ]
                let g = try AVAudioRecorder(url: destino, settings: formato)
                g.record()
                grabador = g
                archivo = destino
                segundos = 0
                marcas = []
                error = nil
                UIApplication.shared.isIdleTimerDisabled = true
                reloj = Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { _ in segundos += 1 }
            } catch {
                self.error = "No se pudo grabar: \(error.localizedDescription)"
            }
        }
    }

    private func detener() {
        grabador?.stop()
        reloj?.invalidate()
        UIApplication.shared.isIdleTimerDisabled = false
        grabador = nil
    }
}
