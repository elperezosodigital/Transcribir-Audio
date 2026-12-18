"""Buscar en todas las grabaciones: devuelve en qué reunión y en qué minuto se dijo algo."""
import json
import unicodedata

from . import db
from .transcribir import quien


def plano(texto: str) -> str:
    """Minúsculas y sin tildes, para que "medicion" encuentre "medición"."""
    return "".join(c for c in unicodedata.normalize("NFD", texto.lower()) if unicodedata.category(c) != "Mn")


def buscar(usuario_id: int, consulta: str, por_reunion: int = 4, limite: int = 60) -> list[dict]:
    palabras = [p for p in plano(consulta).split() if p]
    if not palabras:
        return []
    resultados = []
    for r in db.reuniones_con_texto(usuario_id):
        segmentos = json.loads(r["segmentos"]) if r["segmentos"] else []
        nombres = json.loads(r["hablantes"]) if r["hablantes"] else {}
        coincidencias, total = [], 0
        for i, s in enumerate(segmentos):
            # se mira la frase junto con la siguiente: lo buscado puede quedar partido entre dos
            ventana = plano(s["texto"] + " " + (segmentos[i + 1]["texto"] if i + 1 < len(segmentos) else ""))
            if all(p in ventana for p in palabras) and any(p in plano(s["texto"]) for p in palabras):
                total += 1
                if len(coincidencias) < por_reunion:
                    coincidencias.append({"inicio": s["inicio"], "texto": s["texto"], "quien": quien(s, nombres)})
        en_titulo = all(p in plano(r["titulo"]) for p in palabras)
        en_notas = all(p in plano((r["resumen"] or "") + " " + (r["notas"] or "")) for p in palabras)
        if coincidencias or en_titulo or en_notas:
            resultados.append({
                "id": r["id"], "titulo": r["titulo"], "grabada_en": r["grabada_en"] or r["creada_en"],
                "veces": total, "en_titulo": en_titulo, "en_resumen": en_notas, "coincidencias": coincidencias,
            })
        if len(resultados) >= limite:
            break
    return resultados
