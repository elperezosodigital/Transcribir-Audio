"""Buscar en todas las grabaciones: devuelve en qué reunión y en qué minuto se dijo algo."""
from . import db
from .db import plano  # noqa: F401  (otros módulos lo importan de acá)
from .transcribir import quien


def buscar(usuario_id: int, consulta: str, por_reunion: int = 4, limite: int = 60) -> list[dict]:
    palabras = [p for p in plano(consulta).split() if p]
    if not palabras:
        return []
    resultados = []
    # La base ya descartó las reuniones donde no aparecen todas las palabras; acá solo se miran las que quedan,
    # sobre la copia ya pasada a minúsculas y sin tildes (una frase por línea).
    for r in db.candidatas(usuario_id, palabras):
        lineas = r["lineas"].split("\n") if r["lineas"] else []
        indices, total = [], 0
        if all(p in r["lineas"] for p in palabras):
            for i, linea in enumerate(lineas):
                if not any(p in linea for p in palabras):
                    continue
                # se mira la frase junto con la siguiente: lo buscado puede quedar partido entre dos
                ventana = linea + " " + (lineas[i + 1] if i + 1 < len(lineas) else "")
                if all(p in ventana for p in palabras):
                    total += 1
                    if len(indices) < por_reunion:
                        indices.append(i)
        en_titulo = all(p in r["titulo"] for p in palabras)
        en_notas = all(p in r["otros"] for p in palabras)
        if not (indices or en_titulo or en_notas):
            continue
        d = db.para_mostrar(r["id"])
        if not d:
            continue
        segmentos = d["segmentos"] if len(d["segmentos"]) == len(lineas) else []
        if not (segmentos or en_titulo or en_notas):
            continue  # la transcripción guardada no coincide con su copia para buscar (fila dañada)
        resultados.append({
            "id": r["id"], "titulo": d["titulo"], "grabada_en": r["fecha"],
            "veces": total if segmentos else 0, "en_titulo": en_titulo, "en_resumen": en_notas,
            "coincidencias": [{"inicio": segmentos[i]["inicio"], "texto": segmentos[i]["texto"],
                               "quien": quien(segmentos[i], d["hablantes"])} for i in indices if i < len(segmentos)],
        })
        if len(resultados) >= limite:
            break
    return resultados
