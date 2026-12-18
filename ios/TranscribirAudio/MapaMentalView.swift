import SwiftUI

/// Mapa mental de la reunión: el tema a la izquierda y las ramas hacia la derecha.
/// Se puede mover con el dedo y acercar o alejar pellizcando.
struct MapaMentalView: View {
    let raiz: NodoMapa
    @State private var zoom: CGFloat = 1
    @GestureState private var pellizco: CGFloat = 1

    var body: some View {
        ScrollView([.horizontal, .vertical]) {
            RamaMapa(nodo: raiz, nivel: 0)
                .padding(24)
                .scaleEffect(zoom * pellizco, anchor: .topLeading)
                .frame(minWidth: 0, minHeight: 0, alignment: .topLeading)
        }
        .gesture(
            MagnificationGesture()
                .updating($pellizco) { valor, estado, _ in estado = valor }
                .onEnded { valor in zoom = min(max(zoom * valor, 0.4), 2.5) }
        )
        .overlay(alignment: .bottomTrailing) {
            HStack {
                Button { zoom = max(zoom - 0.2, 0.4) } label: { Image(systemName: "minus.magnifyingglass") }
                Button { zoom = min(zoom + 0.2, 2.5) } label: { Image(systemName: "plus.magnifyingglass") }
            }
            .padding(10)
            .background(.regularMaterial, in: Capsule())
            .padding()
        }
    }
}

/// Un nodo con sus hijos a la derecha, unidos por líneas.
struct RamaMapa: View {
    let nodo: NodoMapa
    let nivel: Int

    private static let colores: [Color] = [.blue, .orange, .green, .purple, .pink, .teal, .indigo, .brown]
    var colorRama: Color

    init(nodo: NodoMapa, nivel: Int, color: Color = .accentColor) {
        self.nodo = nodo
        self.nivel = nivel
        self.colorRama = color
    }

    var body: some View {
        HStack(alignment: .center, spacing: 0) {
            etiqueta
            if !nodo.hijos.isEmpty {
                Rectangle().fill(colorRama.opacity(0.6)).frame(width: 18, height: 2)
                VStack(alignment: .leading, spacing: 10) {
                    ForEach(Array(nodo.hijos.enumerated()), id: \.element.id) { i, hijo in
                        HStack(spacing: 0) {
                            Rectangle().fill(colorDe(i).opacity(0.6)).frame(width: 14, height: 2)
                            AnyView(RamaMapa(nodo: hijo, nivel: nivel + 1, color: colorDe(i)))
                        }
                    }
                }
                .padding(.vertical, 4)
                .overlay(alignment: .leading) {
                    // línea vertical que junta a los hijos
                    if nodo.hijos.count > 1 {
                        Rectangle().fill(colorRama.opacity(0.6)).frame(width: 2).padding(.vertical, 16)
                    }
                }
            }
        }
    }

    private func colorDe(_ i: Int) -> Color {
        nivel == 0 ? RamaMapa.colores[i % RamaMapa.colores.count] : colorRama
    }

    @ViewBuilder
    private var etiqueta: some View {
        let texto = Text(nodo.texto)
            .multilineTextAlignment(.leading)
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: nivel == 0 ? 180 : 220, alignment: .leading)
            .padding(.horizontal, 10)
            .padding(.vertical, 7)
        switch nivel {
        case 0:
            texto.font(.headline).foregroundStyle(.white)
                .background(Color.accentColor, in: RoundedRectangle(cornerRadius: 12))
        case 1:
            texto.font(.subheadline.bold())
                .background(colorRama.opacity(0.18), in: RoundedRectangle(cornerRadius: 10))
                .overlay(RoundedRectangle(cornerRadius: 10).stroke(colorRama, lineWidth: 1.5))
        default:
            texto.font(.footnote)
                .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 8))
        }
    }
}
