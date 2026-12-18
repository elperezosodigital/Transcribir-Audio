import SwiftUI

/// Cuánto habló cada uno, a qué ritmo y la intervención más larga. Sale de la transcripción, sin IA.
struct EstadisticasView: View {
    let reunion: Reunion
    @Environment(\.dismiss) private var cerrar

    struct Fila: Identifiable {
        let hablante: Int?
        let nombre: String
        let segundos: Double
        let palabras: Int
        let masLarga: Double
        var id: String { nombre }
        var porMinuto: Int { segundos > 0 ? Int(Double(palabras) / segundos * 60) : 0 }
    }

    private var filas: [Fila] {
        var porVoz: [Int: (seg: Double, palabras: Int)] = [:]
        var masLarga: [Int: Double] = [:]
        var actual: (h: Int, desde: Double, hasta: Double)?
        for s in reunion.segmentos {
            let h = s.hablante ?? -1
            let dato = porVoz[h] ?? (0, 0)
            porVoz[h] = (dato.seg + max(0, s.fin - s.inicio), dato.palabras + s.texto.split(separator: " ").count)
            if let a = actual, a.h == h { actual = (h, a.desde, s.fin) } else {
                if let a = actual { masLarga[a.h] = max(masLarga[a.h] ?? 0, a.hasta - a.desde) }
                actual = (h, s.inicio, s.fin)
            }
        }
        if let a = actual { masLarga[a.h] = max(masLarga[a.h] ?? 0, a.hasta - a.desde) }
        return porVoz.map { h, d in
            Fila(hablante: h < 0 ? nil : h, nombre: h < 0 ? "Todos" : reunion.nombre(de: h),
                 segundos: d.seg, palabras: d.palabras, masLarga: masLarga[h] ?? 0)
        }
        .sorted { $0.segundos > $1.segundos }
    }

    private var total: Double { filas.reduce(0) { $0 + $1.segundos } }

    var body: some View {
        NavigationStack {
            List {
                Section {
                    LabeledContent("Duración", value: Formato.duracion(reunion.duracionSeg))
                    LabeledContent("Con voz", value: Formato.marca(total))
                    if let d = reunion.duracionSeg, d > 0 {
                        LabeledContent("Silencio", value: "\(max(0, Int((1 - total / Double(d)) * 100))) %")
                    }
                }
                ForEach(filas) { f in
                    Section {
                        VStack(alignment: .leading, spacing: 6) {
                            HStack {
                                Text(f.nombre).font(.headline).foregroundStyle(ColoresHablantes.color(f.hablante))
                                Spacer()
                                Text("\(total > 0 ? Int(f.segundos / total * 100) : 0) %").font(.headline.monospacedDigit())
                            }
                            ProgressView(value: total > 0 ? f.segundos / total : 0).tint(ColoresHablantes.color(f.hablante))
                        }
                        LabeledContent("Tiempo hablando", value: Formato.marca(f.segundos))
                        LabeledContent("Palabras", value: "\(f.palabras)")
                        LabeledContent("Palabras por minuto", value: "\(f.porMinuto)")
                        LabeledContent("Intervención más larga", value: Formato.marca(f.masLarga))
                    }
                }
            }
            .navigationTitle("Estadísticas")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Listo") { cerrar() } } }
        }
    }
}
