import SwiftUI
import UIKit

/// La cámara del iPhone para sacar una foto (pizarrón, etiqueta de un material, una medida).
struct CamaraView: UIViewControllerRepresentable {
    let alSacar: (UIImage) -> Void
    @Environment(\.dismiss) private var cerrar

    static var disponible: Bool { UIImagePickerController.isSourceTypeAvailable(.camera) }

    func makeCoordinator() -> Coordinador { Coordinador(self) }

    func makeUIViewController(context: Context) -> UIImagePickerController {
        let c = UIImagePickerController()
        c.sourceType = .camera
        c.delegate = context.coordinator
        return c
    }

    func updateUIViewController(_ c: UIImagePickerController, context: Context) {}

    final class Coordinador: NSObject, UIImagePickerControllerDelegate, UINavigationControllerDelegate {
        let padre: CamaraView
        init(_ padre: CamaraView) { self.padre = padre }

        func imagePickerController(_ picker: UIImagePickerController,
                                   didFinishPickingMediaWithInfo info: [UIImagePickerController.InfoKey: Any]) {
            if let imagen = info[.originalImage] as? UIImage { padre.alSacar(imagen) }
            padre.cerrar()
        }

        func imagePickerControllerDidCancel(_ picker: UIImagePickerController) { padre.cerrar() }
    }
}

extension UIImage {
    /// JPEG achicado (lado mayor 1600 px): se ve bien y sube rápido.
    func jpegParaSubir() -> Data? {
        let lado: CGFloat = 1600
        let escala = min(1, lado / max(size.width, size.height))
        let nuevo = CGSize(width: size.width * escala, height: size.height * escala)
        let formato = UIGraphicsImageRendererFormat.default()
        formato.scale = 1
        let chica = UIGraphicsImageRenderer(size: nuevo, format: formato).image { _ in draw(in: CGRect(origin: .zero, size: nuevo)) }
        return chica.jpegData(compressionQuality: 0.75)
    }
}
