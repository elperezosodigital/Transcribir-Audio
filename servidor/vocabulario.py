"""Vocabulario propio: palabras que Whisper tiene que reconocer (nombres, marcas, materiales)
y correcciones automáticas ("cuando escribas X, poné Y")."""
import re

# Whisper acepta unas 220 "fichas" de pista; con este tope de letras entra de sobra.
MAX_PISTA = 600


def lista(texto: str | None) -> list[str]:
    """Una palabra o frase por línea (o separadas por coma), sin repetidas."""
    vistas, salida = set(), []
    for parte in re.split(r"[\n,;]+", texto or ""):
        palabra = parte.strip()
        if palabra and palabra.lower() not in vistas:
            vistas.add(palabra.lower())
            salida.append(palabra)
    return salida


def pista(*textos: str | None) -> str | None:
    """Junta las palabras del usuario y del cliente en la pista que se le pasa a Whisper.
    Van primero las del cliente (el último texto), que son las más importantes para esa grabación."""
    palabras: list[str] = []
    for texto in reversed(textos):
        palabras += [p for p in lista(texto) if p.lower() not in {x.lower() for x in palabras}]
    salida = ""
    for p in palabras:
        if len(salida) + len(p) + 2 > MAX_PISTA:
            break
        salida += (", " if salida else "") + p
    return salida or None


def limpiar_reemplazos(reemplazos: list[dict] | None) -> list[dict]:
    limpios = []
    for r in reemplazos or []:
        de, a = str(r.get("de") or "").strip()[:100], str(r.get("a") or "").strip()[:100]
        if de and de != a:
            limpios.append({"de": de, "a": a})
    return limpios[:300]


def _patron(de: str) -> re.Pattern:
    # palabra completa, sin distinguir mayúsculas: "calacata" no toca "calacatas"
    return re.compile(rf"(?<!\w){re.escape(de)}(?!\w)", re.IGNORECASE)


def reemplazar(texto: str, reemplazos: list[dict]) -> tuple[str, int]:
    """Devuelve el texto corregido y cuántos cambios hizo."""
    total = 0
    for r in reemplazos:
        texto, n = _patron(r["de"]).subn(lambda _: r["a"], texto)
        total += n
    return texto, total


def corregir_segmentos(segmentos: list[dict], reemplazos: list[dict]) -> tuple[list[dict], int]:
    if not reemplazos:
        return segmentos, 0
    total, salida = 0, []
    for s in segmentos:
        texto, n = reemplazar(s["texto"], reemplazos)
        total += n
        salida.append({**s, "texto": texto} if n else s)
    return salida, total
