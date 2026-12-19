"""Preguntas sobre todas las grabaciones juntas ("¿qué color de azulejo eligió Kamal?").

Ninguna IA chica puede leer todas las reuniones a la vez, así que primero se buscan los pedazos que
hablan del tema y solo esos se le pasan al modelo:
1. La IA traduce la pregunta a palabras clave en inglés y en español (las reuniones son en inglés y
   las notas en español).
2. Se puntúan los pedazos de transcripción, los resúmenes y los puntos clave por esas palabras.
3. El modelo responde leyendo solo lo mejor puntuado, y dice de qué reunión sale cada cosa.
"""
import json
import math
import re

from . import db, resumen
from .buscar import plano
from .transcribir import marca, quien

VENTANA = 4          # frases seguidas que forman un pedazo de transcripción
MAX_PEDAZOS = 14     # pedazos de transcripción que lee el modelo
MAX_RESUMENES = 4

VACIAS = set("""a al algo como con cual cuales cuando de del el ella ellas ellos en entre era es esa ese eso esta este
esto fue fueron ha hay la las le les lo los mas me mi muy no nos o para pero por que qué se ser si sin sobre su sus
también te tu un una uno y ya the a an and are as at be but by did do does for from had has have he her his how i if in
is it its me my no not of on or our she so that the their them then there they this to was we were what when where
which who will with would you your dijo dijeron quedamos quedó cuánto cuanto cuánta donde dónde""".split())

ESQUEMA_CLAVES = {"type": "object", "properties": {"palabras": {"type": "array", "items": {"type": "string"}}},
                  "required": ["palabras"]}


def _palabras(texto: str) -> list[str]:
    return [p for p in re.findall(r"\w+", plano(texto)) if len(p) > 2 and p not in VACIAS]


def palabras_clave(pregunta: str) -> list[str]:
    """Palabras de la pregunta más sus traducciones y sinónimos que propone la IA."""
    propias = _palabras(pregunta)
    try:
        crudo = resumen._chat([{"role": "user", "content": (
            "Dame palabras clave para buscar la respuesta a esta pregunta en transcripciones de reuniones de "
            "remodelación que están en inglés y en español. Incluí cada término en los dos idiomas y sinónimos "
            "(por ejemplo azulejo, tile, cerámica). Entre 4 y 15 palabras sueltas, sin frases. Respondé solo JSON "
            '{"palabras": [...]}.\n\nPREGUNTA: ' + pregunta)}], esquema=ESQUEMA_CLAVES, temperatura=0)
        extra = json.loads(crudo).get("palabras", [])
    except Exception:  # sin palabras extra se busca igual con las de la pregunta
        extra = []
    for p in extra if isinstance(extra, list) else []:
        propias += _palabras(str(p))
    return list(dict.fromkeys(propias))[:25]


def _puntaje(texto_plano: str, claves: list[str], idf: dict[str, float]) -> float:
    return sum(idf[c] for c in claves if c in texto_plano)


def buscar_contexto(usuario_id: int, claves: list[str]) -> tuple[str, list[dict]]:
    """Arma el texto que lee el modelo y la lista de fuentes (reunión y minuto)."""
    reuniones = db.reuniones_con_texto(usuario_id)
    pedazos: list[dict] = []
    resumenes: list[dict] = []
    puntos_de_todas = db.puntos_por_reunion(usuario_id)  # una sola consulta en vez de una por reunión
    for r in reuniones:
        segmentos = [s for s in db._json(r["segmentos"], []) if isinstance(s, dict) and "texto" in s]
        nombres = db._json(r["hablantes"], {})
        fecha = (r["grabada_en"] or r["creada_en"] or "")[:10]
        for i in range(0, len(segmentos), VENTANA // 2):  # pedazos que se pisan a la mitad
            grupo = segmentos[i:i + VENTANA]
            if not grupo:
                continue
            texto = " ".join(f"{quien(s, nombres) + ': ' if quien(s, nombres) else ''}{s['texto']}" for s in grupo)
            pedazos.append({"id": r["id"], "titulo": r["titulo"], "fecha": fecha, "inicio": grupo[0]["inicio"],
                            "texto": texto, "plano": plano(texto)})
        puntos = puntos_de_todas.get(r["id"], [])
        texto = (r["resumen"] or "") + "\n" + (r["notas"] or "") + "\n" + "\n".join(
            f"- {p['tipo']}: {p['texto']}" for p in puntos)
        if texto.strip():
            resumenes.append({"id": r["id"], "titulo": r["titulo"], "fecha": fecha, "texto": texto[:3000], "plano": plano(texto)})

    total = max(len(pedazos) + len(resumenes), 1)
    idf = {c: math.log(1 + total / (1 + sum(c in p["plano"] for p in pedazos + resumenes))) for c in claves}
    for p in pedazos + resumenes:  # el puntaje de cada pedazo se calcula una sola vez
        p["puntaje"] = _puntaje(p["plano"], claves, idf)
    mejores = sorted((p for p in pedazos if p["puntaje"] > 0), key=lambda p: -p["puntaje"])[:MAX_PEDAZOS]
    mejores_resumenes = sorted((r for r in resumenes if r["puntaje"] > 0), key=lambda r: -r["puntaje"])[:MAX_RESUMENES]

    partes, fuentes = [], []
    for r in mejores_resumenes:
        partes.append(f"### Notas de la reunión «{r['titulo']}» ({r['fecha']})\n{r['texto']}")
        fuentes.append({"id": r["id"], "titulo": r["titulo"], "inicio": None})
    for p in sorted(mejores, key=lambda p: (p["fecha"], p["id"], p["inicio"])):
        partes.append(f"### Reunión «{p['titulo']}» ({p['fecha']}), minuto {marca(p['inicio'])}\n{p['texto']}")
        fuentes.append({"id": p["id"], "titulo": p["titulo"], "inicio": p["inicio"]})
    # una fuente por reunión y minuto, en orden
    vistas, unicas = set(), []
    for f in fuentes:
        if (f["id"], f["inicio"]) not in vistas:
            vistas.add((f["id"], f["inicio"]))
            unicas.append(f)
    return "\n\n".join(partes), unicas


def responder(usuario_id: int, pregunta: str) -> tuple[str, list[dict]]:
    claves = palabras_clave(pregunta)
    contexto, fuentes = buscar_contexto(usuario_id, claves)
    if not contexto:
        return "No encontré nada sobre eso en tus grabaciones.", []
    prompt = f"""Respondé la pregunta usando SOLO estos pedazos de varias reuniones de trabajo (transcripciones automáticas
que pueden tener errores, y notas). Respondé en español, claro y corto. Cuando digas algo, indicá de qué reunión sale,
con su nombre entre comillas angulares como «Nombre de la reunión», y el minuto si lo tenés. Si hay datos que se
contradicen entre reuniones, decí cuál es el más reciente. Si la respuesta no está, decilo; no inventes.

{contexto}

PREGUNTA: {pregunta}"""
    respuesta = resumen._chat([{"role": "user", "content": prompt}])
    # solo se muestran como fuentes las reuniones que la respuesta nombra (o todas si no nombra ninguna)
    nombradas = [f for f in fuentes if f"«{f['titulo']}»" in respuesta]
    return respuesta, (nombradas or fuentes)[:12]
