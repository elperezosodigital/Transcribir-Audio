import SwiftUI
import UIKit

/// Campo de contraseña con un ojo para ver u ocultar lo escrito. Siempre arranca oculto.
struct CampoContrasena: View {
    let titulo: String
    @Binding var texto: String
    var tipo: UITextContentType = .password

    @State private var mostrar = false

    var body: some View {
        HStack {
            CampoTexto(titulo: titulo, texto: $texto, tipo: tipo, mostrar: mostrar)

            Button { mostrar.toggle() } label: {
                Image(systemName: mostrar ? "eye.slash" : "eye")
                    .foregroundStyle(.secondary)
                    .frame(minWidth: 44, minHeight: 32)
                    .contentShape(Rectangle())
            }
            // Sin esto, dentro de un Form toda la fila cuenta como botón
            .buttonStyle(.borderless)
            .accessibilityLabel(mostrar ? "Ocultar contraseña" : "Mostrar contraseña")
        }
    }
}

/// Un solo campo de UIKit para los dos modos. Cambiar entre SecureField y TextField perdía lo escrito:
/// iOS vacía un campo oculto con la primera letra que se escribe al volver a él.
private struct CampoTexto: UIViewRepresentable {
    let titulo: String
    @Binding var texto: String
    let tipo: UITextContentType
    let mostrar: Bool

    func makeCoordinator() -> Coordinador { Coordinador(texto: $texto) }

    func makeUIView(context: Context) -> CampoQueNoSeVacia {
        let campo = CampoQueNoSeVacia()
        campo.placeholder = titulo
        campo.textContentType = tipo
        campo.isSecureTextEntry = !mostrar
        campo.font = .preferredFont(forTextStyle: .body)
        campo.adjustsFontForContentSizeCategory = true
        // Que el teclado no corrija, sugiera ni complete la contraseña cuando está visible
        campo.autocapitalizationType = .none
        campo.autocorrectionType = .no
        campo.spellCheckingType = .no
        campo.inlinePredictionType = .no
        campo.smartQuotesType = .no
        campo.smartDashesType = .no
        campo.smartInsertDeleteType = .no
        campo.setContentHuggingPriority(.defaultLow, for: .horizontal)
        campo.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        campo.delegate = context.coordinator
        campo.addTarget(context.coordinator, action: #selector(Coordinador.cambio(_:)), for: .editingChanged)
        return campo
    }

    func updateUIView(_ campo: CampoQueNoSeVacia, context: Context) {
        context.coordinator.texto = $texto
        if campo.text != texto { campo.text = texto }
        if campo.isSecureTextEntry == mostrar { campo.isSecureTextEntry = !mostrar }
    }

    final class Coordinador: NSObject, UITextFieldDelegate {
        var texto: Binding<String>

        init(texto: Binding<String>) { self.texto = texto }

        @objc func cambio(_ campo: UITextField) {
            let nuevo = campo.text ?? ""
            if texto.wrappedValue != nuevo { texto.wrappedValue = nuevo }
        }

        func textFieldShouldReturn(_ campo: UITextField) -> Bool {
            campo.resignFirstResponder()
            return true
        }
    }
}

/// Al ocultar el texto o volver al campo, reescribe lo que ya había: así iOS lo toma como recién
/// escrito y no lo borra con la próxima letra.
private final class CampoQueNoSeVacia: UITextField {
    override var isSecureTextEntry: Bool {
        didSet { if isFirstResponder { reescribir() } }
    }

    override func becomeFirstResponder() -> Bool {
        let listo = super.becomeFirstResponder()
        if listo { reescribir() }
        return listo
    }

    private func reescribir() {
        guard isSecureTextEntry, let escrito = text, !escrito.isEmpty else { return }
        text = ""
        insertText(escrito)
    }
}
