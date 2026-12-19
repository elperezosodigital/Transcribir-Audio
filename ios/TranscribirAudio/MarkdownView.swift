import SwiftUI

/// Muestra el Markdown simple que genera el server: títulos ##, viñetas y **negritas**.
struct MarkdownView: View, Equatable {
    let texto: String

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            ForEach(Array(texto.components(separatedBy: .newlines).enumerated()), id: \.offset) { _, linea in
                fila(linea.trimmingCharacters(in: .whitespaces))
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .textSelection(.enabled)
    }

    @ViewBuilder
    private func fila(_ linea: String) -> some View {
        if linea.hasPrefix("### ") {
            Text(enLinea(String(linea.dropFirst(4)))).font(.headline).padding(.top, 6)
        } else if linea.hasPrefix("## ") {
            Text(enLinea(String(linea.dropFirst(3)))).font(.title3.bold()).padding(.top, 10)
        } else if linea.hasPrefix("# ") {
            Text(enLinea(String(linea.dropFirst(2)))).font(.title2.bold())
        } else if linea.hasPrefix("- ") || linea.hasPrefix("* ") {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text("•")
                Text(enLinea(String(linea.dropFirst(2))))
            }
        } else if !linea.isEmpty {
            Text(enLinea(linea))
        }
    }

    private func enLinea(_ s: String) -> AttributedString {
        (try? AttributedString(markdown: s)) ?? AttributedString(s)
    }
}
