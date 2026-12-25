import Foundation

/// Un monto de plata que se dijo en la grabación, con el pedacito del audio donde se dice.
struct Monto: Hashable, Identifiable {
    /// Tal como quedó escrito: "$1,500 to $2,000", "a hundred bucks", "25,000"
    let texto: String
    /// Segundos de la grabación entre los que se escucha
    let desde: Double
    let hasta: Double
    var id: String { "\(desde)-\(texto)" }
}

/// Encuentra los montos en la transcripción (inglés y español), para confirmarlos escuchando.
/// Whisper escribe mal los precios seguido, así que ante la duda se marca: mejor uno de más que uno de menos.
enum Montos {
    // MARK: Las piezas de la expresión

    private static let cifra = #"\d+(?:[.,]\d+)*"#
    private static let multiplo = #"(?:k\b|grand\b|thousand\b|hundred\b|million\b|mil(?:es)?\b|mill[oó]n(?:es)?\b)"#
    private static let moneda = #"(?:dollars?|bucks?|grand|usd|d[oó]lar(?:es)?|colones|pesos)\b"#

    private static let chicos = [
        "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve", "thirteen",
        "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen", "twenty", "thirty", "forty", "fifty",
        "sixty", "seventy", "eighty", "ninety", "un", "una", "uno", "dos", "tres", "cuatro", "cinco", "seis", "siete",
        "ocho", "nueve", "diez", "once", "doce", "trece", "catorce", "quince", "diecis[eé]is", "diecisiete", "dieciocho",
        "diecinueve", "veinte", "veinti[a-zéóú]+", "treinta", "cuarenta", "cincuenta", "sesenta", "setenta", "ochenta",
        "noventa",
    ].joined(separator: "|")
    /// Palabras que por sí solas ya son una cantidad grande
    private static let grandes =
        "hundred|thousand|million|cien|ciento|doscient[oa]s|trescient[oa]s|cuatrocient[oa]s|quinient[oa]s|seiscient[oa]s"
            + "|setecient[oa]s|ochocient[oa]s|novecient[oa]s|mil|mill[oó]n(?:es)?"

    /// "two thousand five hundred", "a hundred", "dos mil quinientos", "cincuenta y cinco", "twenty-five"
    private static let numeroEscrito =
        #"\b(?:(?:an?|another|extra)[\s-]+)*(?:"# + chicos + "|" + grandes + #")\b(?:[\s-]+(?:(?:and|y)[\s-]+)?(?:"#
            + chicos + "|" + grandes + #")\b)*"#

    private static let numero = "(?:\(cifra)(?:\\s?\(multiplo))*|\(numeroEscrito))"
    private static let hastaOtro = #"\s*(?:to|or|a|o|-|–)\s*"#
    private static let porUnidad =
        #"\s*(?:an hour\b|(?:per|a)\s+(?:hour|day|sq|square|foot|feet|linear)\b|por (?:hora|d[ií]a|pie|metro)\b|la hora\b|el (?:pie|metro)\b)"#

    private static func armar(_ patron: String) -> NSRegularExpression {
        // los patrones son fijos y se prueban en pruebas/montos: no pueden fallar en el teléfono
        try! NSRegularExpression(pattern: patron, options: [.caseInsensitive])
    }

    /// Lo que seguro es plata: "$300", "$1,500 to $2,000", "300 bucks", "ocho dólares", "10 or 12 dollars"
    private static let seguros = armar(
        "\\$\\s?\(cifra)(?:\\s?\(multiplo))*(?:\(hastaOtro)\\$?\\s?\(cifra)(?:\\s?\(multiplo))*)?(?:\\s*\(moneda))?"
            + "|(?:\(numero)\(hastaOtro))?\(numero)\\s*(?:de\\s+)?\(moneda)")
    /// La frase anterior quedó cortada en el número y esta arranca con "dollars each"
    private static let cortados = armar(#"(?<=^\W{0,3})\b(?:dollars|bucks|d[oó]lares|colones)\b"#)
    /// Un número suelto: es plata si es grande o si la frase habla de precios
    private static let sueltos = armar("(?<![\\p{L}\\d.,:/#-])\(numero)(?![\\p{L}\\d:/])")
    private static let porUnidadDespues = armar("^\(porUnidad)")

    private static let hablaDePrecio = armar(
        #"\b(?:cost\w*|charg\w*|pric\w*|pay\w*|paid|budget\w*|quot\w*|estimat\w*|labor|deposit\w*|expens\w*|cheap\w*|spend\w*|spent|money|cuest\w*|cost[oó]\w*|cobr\w*|preci\w*|pag[aoué]\w*|presupuest\w*|cotiz\w*|mano de obra|dep[oó]sito\w*|car[oa]s?|barat\w*|plata|dinero|vale\w*)\b"#)
    /// Medidas, porcentajes, tiempos y cantidades: "2,000 square feet", "a hundred percent", "300 pounds"
    private static let noEsPlata = armar(
        #"^\s*(?:%|"|”|″|'|°|percent|por ?ciento|sq\b|square|feet|foot|ft\b|inch\w*|yards?|meters?|metros?|pies?\b|pulgadas?|cent[ií]metros?|cm\b|mm\b|miles?\b|pounds?|lbs?\b|libras?|kilos?|gallons?|galones|watts?|volts?|voltios|amps?|degrees?|grados?|times?\b|veces|years?|a[nñ]os?|months?|mes(?:es)?\b|weeks?|semanas?|days?|d[ií]as?|hours?|horas?|minutes?|minutos?|seconds?|segundos?|people|personas?|pieces?|piezas?|tiles?|gracias|am\b|pm\b|a\.m|p\.m)"#)

    // MARK: Buscar

    /// Los pedazos del texto que son montos, en orden y sin pisarse.
    static func rangos(en texto: String) -> [Range<String.Index>] {
        // la mayoría de las frases no tiene ningún número: se descartan sin pasar por todo lo demás
        let ns = texto as NSString
        let todo = NSRange(location: 0, length: ns.length)
        var encontrados = seguros.matches(in: texto, range: todo).map(\.range)
        encontrados += cortados.matches(in: texto, range: todo).map(\.range)

        var habla: Bool?
        for m in sueltos.matches(in: texto, range: todo) {
            if encontrados.contains(where: { NSIntersectionRange($0, m.range).length > 0 }) { continue }
            let palabra = ns.substring(with: m.range)
            let resto = ns.substring(from: NSMaxRange(m.range))
            let largoResto = NSRange(location: 0, length: (resto as NSString).length)
            let conUnidad = porUnidadDespues.firstMatch(in: resto, range: largoResto) != nil
            if !conUnidad, noEsPlata.firstMatch(in: resto, range: largoResto) != nil { continue }
            if habla == nil { habla = hablaDePrecio.firstMatch(in: texto, range: todo) != nil }
            if esPlata(palabra, conUnidad: conUnidad, hablaDePrecio: habla!) { encontrados.append(m.range) }
        }
        return encontrados.sorted { $0.location < $1.location }.compactMap { Range($0, in: texto) }
    }

    private static func esPlata(_ palabra: String, conUnidad: Bool, hablaDePrecio: Bool) -> Bool {
        let p = palabra.lowercased()
        if conUnidad { return p.contains(where: \.isNumber) || hablaDePrecio }
        guard p.contains(where: \.isNumber) else {
            // escrito con letras: solo si dice cien, mil, thousand...
            return p.range(of: "\\b(?:\(grandes))\\b", options: .regularExpression) != nil
        }
        if p.range(of: multiplo, options: .regularExpression) != nil { return true }  // 25k, 3 thousand
        if p.range(of: #"^\d{1,3}(?:[.,]\d{3})+(?:[.,]\d{2})?$"#, options: .regularExpression) != nil { return true }  // 25,000
        guard let n = Double(p.replacingOccurrences(of: ",", with: ".")) else { return false }
        if n >= 1900, n <= 2100, n != 2000 { return false }  // casi siempre es un año
        return hablaDePrecio && n >= 50
    }

    /// Los montos de cada frase: [posición de la frase: sus montos]. Solo aparecen las frases que tienen alguno.
    static func buscar(en segmentos: [Segmento]) -> [Int: [Monto]] {
        var resultado: [Int: [Monto]] = [:]
        for (i, s) in segmentos.enumerated() {
            let encontrados = rangos(en: s.texto)
            guard !encontrados.isEmpty else { continue }
            let largo = Double(max(s.texto.count, 1))
            resultado[i] = encontrados.map { r in
                let a = Double(s.texto.distance(from: s.texto.startIndex, to: r.lowerBound)) / largo
                let b = Double(s.texto.distance(from: s.texto.startIndex, to: r.upperBound)) / largo
                var tramo = pedacito(inicio: s.inicio, fin: s.fin, desde: a, hasta: b)
                // "...que cuesta ocho / dólares cada una": el número quedó en la frase anterior
                if a < 0.05, i > 0, s.inicio - segmentos[i - 1].fin < 2 {
                    tramo.desde = max(segmentos[i - 1].inicio, min(tramo.desde, s.inicio - 4))
                }
                return Monto(texto: String(s.texto[r]), desde: tramo.desde, hasta: tramo.hasta)
            }
        }
        return resultado
    }

    /// El server guarda cuándo empieza y termina cada frase, no cada palabra: el momento del monto se calcula
    /// por su lugar en la frase, con 5 segundos de margen de cada lado. Una frase corta suena entera.
    static func pedacito(inicio: Double, fin: Double, desde a: Double, hasta b: Double) -> (desde: Double, hasta: Double) {
        let dura = max(fin - inicio, 0)
        let margen = 5.0
        return (max(0, inicio - 1, inicio + dura * a - margen), min(fin + 1, inicio + dura * b + margen))
    }
}
