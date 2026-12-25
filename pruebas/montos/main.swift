// Pruebas de los montos. En la Mac (o en Linux con Swift), desde la raíz del repo:
//   swiftc ios/TranscribirAudio/Montos.swift pruebas/montos/main.swift -o /tmp/montos && /tmp/montos
// Con un .txt de transcripción ("[mm:ss] frase" por línea) muestra los montos que marca.
import Foundation

/// El mismo de Modelos.swift, que no compila suelto porque usa SwiftUI
struct Segmento { let inicio: Double; let fin: Double; let texto: String }

let casos: [(String, [String])] = [
    ("and the vanity itself is like 300 bucks", ["300 bucks"]),
    ("you go with a tile that's like $6 per square feet", ["$6"]),
    ("So it's a $1,000 just labor, and $2,000 everything, right?", ["$1,000", "$2,000"]),
    ("They usually charge anywhere from $1,500 to $2,000", ["$1,500 to $2,000"]),
    ("You can tell me, I have 25,000 and I can get materials", ["25,000"]),
    ("a hundred bucks after and then it works", ["a hundred bucks"]),
    ("So that's like another hundred bucks. Then demolition, around 2,000 altogether.", ["another hundred bucks", "2,000"]),
    ("then it's a more extra thousand.", ["extra thousand"]),
    ("two thousand five hundred for the bathroom", ["two thousand five hundred"]),
    ("we charge 1500 for that", ["1500"]),
    ("it's gonna be 25k or 30 thousand", ["25k", "30 thousand"]),
    ("hinges that are eight dollars each", ["eight dollars"]),
    ("dollars each and you want hinges", ["dollars"]),
    ("I charge 75 an hour", ["75"]),
    ("$2.5 million", ["$2.5 million"]),
    ("it costs $6,000.", ["$6,000"]),
    ("Son dos mil quinientos dólares", ["dos mil quinientos dólares"]),
    ("El baño cuesta 6.000 más o menos", ["6.000"]),
    ("te cobro ciento cincuenta por eso", ["ciento cincuenta"]),
    ("la mano de obra son 800", ["800"]),
    ("entre 10 y 12 dólares el pie", ["12 dólares"]),
    // Lo que no es plata
    ("so that we are not 100% losing", []),
    ("I'm a hundred percent sure", []),
    ("the house is 2,000 square feet", []),
    ("we have two bathrooms and 3 windows", []),
    ("see you on 12/15 at 10:30", []),
    ("we built it in 2019 and it cost a lot", []),
    ("muchas gracias, mil gracias", []),
    ("it is cheaper than getting one 3d scanner", []),
    ("the cabinet is 36 inches and costs more", []),
    ("I told you a thousand times", []),
    ("", []),
]
var fallas = 0
func verificar(_ bien: Bool, _ mensaje: String) { if !bien { fallas += 1; print("FALLA: \(mensaje)") } }

for (texto, esperado) in casos {
    let dio = Montos.rangos(en: texto).map { String(texto[$0]) }
    verificar(dio == esperado, "«\(texto)» dio \(dio), se esperaba \(esperado)")
}

// Frase corta: suena entera
let corta = Montos.buscar(en: [Segmento(inicio: 10, fin: 14, texto: "it's 300 bucks")])[0]![0]
verificar(corta.desde == 9 && corta.hasta == 15, "frase corta: \(corta)")
// Frase larga: suena solo alrededor del monto, que está al final
let relleno = String(repeating: "bla ", count: 100)
let larga = Montos.buscar(en: [Segmento(inicio: 0, fin: 60, texto: relleno + "$500")])[0]![0]
verificar(larga.desde > 50 && larga.hasta == 61, "frase larga: \(larga)")
// Número cortado entre dos frases: arranca en la anterior
let cortado = Montos.buscar(en: [Segmento(inicio: 0, fin: 5, texto: "they are eight"),
                                 Segmento(inicio: 5, fin: 9, texto: "dollars each")])
verificar(cortado[1]?[0].desde == 1, "cortado: \(cortado)")
verificar(Montos.buscar(en: [Segmento(inicio: 0, fin: 0, texto: "$5")])[0]![0].desde == 0, "duración cero")

if CommandLine.arguments.count > 1 {
    let lineas = try! String(contentsOfFile: CommandLine.arguments[1], encoding: .utf8).split(separator: "\n")
    var total = 0
    for l in lineas {
        let texto = String(l.split(separator: "]", maxSplits: 1).last ?? "")
        let r = Montos.rangos(en: texto).map { String(texto[$0]) }
        if !r.isEmpty { total += r.count; print("\(r)  \(l)") }
    }
    print("\(total) montos en \(lineas.count) frases")
}
print(fallas == 0 ? "Todo bien: \(casos.count + 4) pruebas" : "\(fallas) fallas")
exit(fallas == 0 ? 0 : 1)
