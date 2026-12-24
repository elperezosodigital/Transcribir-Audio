import SwiftUI

/// Campo de contraseña con un ojo para ver u ocultar lo escrito. Siempre arranca oculto.
struct CampoContrasena: View {
    let titulo: String
    @Binding var texto: String
    var tipo: UITextContentType = .password

    private enum Campo { case oculto, visible }
    @State private var mostrar = false
    @FocusState private var foco: Campo?

    var body: some View {
        HStack {
            Group {
                if mostrar {
                    TextField(titulo, text: $texto)
                        .focused($foco, equals: .visible)
                } else {
                    SecureField(titulo, text: $texto)
                        .focused($foco, equals: .oculto)
                }
            }
            .textContentType(tipo)
            .textInputAutocapitalization(.never)
            .autocorrectionDisabled()

            Button(action: alternar) {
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

    private func alternar() {
        let escribiendo = foco != nil
        mostrar.toggle()
        // Son dos campos distintos: se pasa el foco al nuevo para que no se cierre el teclado
        if escribiendo {
            let destino: Campo = mostrar ? .visible : .oculto
            Task { @MainActor in foco = destino }
        }
    }
}
