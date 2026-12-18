import SwiftUI
import UIKit

/// Un archivo bajado del server, listo para la hoja de compartir (Mail, WhatsApp, Archivos...).
struct ArchivoCompartido: Identifiable {
    let id = UUID()
    let url: URL
}

/// La hoja de compartir de iOS, para archivos que se bajan en el momento.
struct HojaCompartir: UIViewControllerRepresentable {
    let elementos: [Any]

    func makeUIViewController(context: Context) -> UIActivityViewController {
        UIActivityViewController(activityItems: elementos, applicationActivities: nil)
    }

    func updateUIViewController(_ controller: UIActivityViewController, context: Context) {}
}

/// Los formatos que se pueden exportar desde una reunión.
enum FormatoExportar: String, CaseIterable, Identifiable {
    case pdf, docx, txt, md, srt, audio

    var id: String { rawValue }

    var nombre: String {
        switch self {
        case .pdf: "PDF"
        case .docx: "Word (.docx)"
        case .txt: "Texto"
        case .md: "Markdown"
        case .srt: "Subtítulos (.srt)"
        case .audio: "Audio"
        }
    }

    var icono: String {
        switch self {
        case .pdf: "doc.richtext"
        case .docx: "doc.text"
        case .txt: "text.alignleft"
        case .md: "number"
        case .srt: "captions.bubble"
        case .audio: "waveform"
        }
    }

    /// Los que llevan resumen / mapa / transcripción y dejan elegir qué incluir.
    var eligeContenido: Bool { [.pdf, .docx, .txt, .md].contains(self) }
}
