"""Todo lo que usa el modelo local de Ollama (gratis, corre en el server):
resumen con plantillas, mapa mental y preguntas a una grabación."""
import json

import httpx

from . import config
from .transcribir import como_texto, marca

# Cada plantilla es la lista de secciones que tiene que tener el resumen. Para sumar una nueva,
# agregá una entrada acá: la app la muestra sola (la pide a /api/plantillas).
PLANTILLAS: dict[str, dict] = {
    "reunion": {
        "nombre": "Reunión general",
        "descripcion": "Resumen, temas, decisiones, tareas y dudas",
        "secciones": """## Resumen
Un párrafo de 4 a 6 oraciones: de qué se trató y en qué quedaron.

## Temas tratados
Viñetas cortas, en el orden en que salieron.

## Decisiones y acuerdos
Viñetas. Incluí montos, fechas y medidas tal como se dijeron. Si no hubo, escribí "Ninguna clara".

## Tareas pendientes
Viñetas con formato "**Quién**: qué, para cuándo" (poné "sin fecha" o "no queda claro quién" si no se dijo).

## Dudas o puntos a confirmar
Cosas que quedaron abiertas o que la transcripción no deja clara.""",
    },
    "visita_obra": {
        "nombre": "Visita a obra / remodelación",
        "descripcion": "Ambientes, medidas, materiales, presupuesto y próximos pasos",
        "secciones": """## Resumen
Tres o cuatro oraciones: qué quiere hacer el cliente y en qué quedaron.

## Ambientes y trabajos
Por cada ambiente (cocina, baño, pisos...), una sub-sección "### Ambiente" con viñetas de lo que se quiere hacer.

## Medidas, materiales y terminaciones
Viñetas con medidas, cantidades, marcas, colores y modelos tal como se dijeron.

## Presupuesto y plazos
Montos, formas de pago, fechas de inicio o entrega que se mencionaron. Si no se habló, "No se habló".

## Lo que preocupa o pide especialmente el cliente
Viñetas.

## Próximos pasos
Viñetas con formato "**Quién**: qué, para cuándo".

## A confirmar o medir
Cosas que quedaron abiertas, medidas que faltan o datos dudosos de la transcripción.""",
    },
    "venta": {
        "nombre": "Llamada de venta / cotización",
        "descripcion": "Necesidad del cliente, presupuesto, objeciones y siguiente paso",
        "secciones": """## Resumen
Tres o cuatro oraciones sobre el cliente y qué busca.

## Necesidades y motivos
Viñetas: qué necesita y por qué ahora.

## Presupuesto y forma de decidir
Cuánto quiere gastar, quién decide, plazos y si compara con otros.

## Objeciones o dudas del cliente
Viñetas, con lo que se le respondió.

## Qué se le ofreció
Viñetas con precios y condiciones tal como se dijeron.

## Siguiente paso
Viñetas con formato "**Quién**: qué, para cuándo".

## Qué tan probable es cerrar
Una oración con la razón, basada solo en lo que se dijo.""",
    },
    "seguimiento": {
        "nombre": "Seguimiento de obra",
        "descripcion": "Avances, problemas, cambios pedidos y pagos",
        "secciones": """## Resumen
Tres o cuatro oraciones sobre cómo va el trabajo.

## Avances
Viñetas de lo que ya se hizo.

## Problemas o atrasos
Viñetas, con la causa si se dijo.

## Cambios que pidió el cliente
Viñetas, con su costo o impacto en el plazo si se habló.

## Pagos
Lo que se habló de pagos, adelantos o saldos. Si nada, "No se habló".

## Próximos pasos
Viñetas con formato "**Quién**: qué, para cuándo".""",
    },
    "nota_voz": {
        "nombre": "Nota de voz / ideas",
        "descripcion": "Ideas principales y cosas para hacer",
        "secciones": """## En pocas palabras
Dos o tres oraciones.

## Ideas
Viñetas cortas, una idea por viñeta.

## Para hacer
Viñetas con las tareas que se mencionan. Si no hay, "Nada concreto".""",
    },
    "entrevista": {
        "nombre": "Entrevista",
        "descripcion": "Perfil, respuestas clave, puntos fuertes y dudas",
        "secciones": """## Resumen
Tres o cuatro oraciones sobre la persona entrevistada.

## Experiencia y habilidades
Viñetas.

## Respuestas destacadas
Viñetas con lo más importante que respondió, con la hora entre corchetes.

## Puntos fuertes
Viñetas.

## Dudas o puntos débiles
Viñetas.

## Próximos pasos
Viñetas.""",
    },
    "clase": {
        "nombre": "Charla o capacitación",
        "descripcion": "Conceptos clave, ejemplos y preguntas",
        "secciones": """## Resumen
Un párrafo.

## Conceptos clave
Viñetas: cada concepto en negrita y una explicación corta.

## Ejemplos que se dieron
Viñetas.

## Preguntas y respuestas
Viñetas con las preguntas que surgieron y lo que se respondió.

## Para repasar
Viñetas.""",
    },
    "personalizada": {
        "nombre": "Personalizada",
        "descripcion": "Escribís vos qué querés que saque",
        "secciones": "",
    },
}
PLANTILLA_DEFECTO = "reunion"

# Los modelos chicos rinden mejor con textos acotados; una reunión de 1 hora entra de sobra.
MAX_CARACTERES = 60_000


def _contexto(segmentos: list[dict], nombres: dict | None) -> str:
    texto = como_texto(segmentos, nombres)
    if len(texto) > MAX_CARACTERES:
        texto = texto[:MAX_CARACTERES] + "\n[... transcripción recortada ...]"
    return texto


def _aviso_hablantes(segmentos: list[dict]) -> str:
    if any("hablante" in s for s in segmentos):
        return ("Cada línea dice quién habla (un nombre o \"Persona 1\", \"Persona 2\"...). La separación de voces es "
                "automática y puede equivocarse. Usá esos nombres cuando digas quién dijo o tiene que hacer algo.")
    return "La transcripción no dice quién habla."


def _chat(mensajes: list[dict], como_json: bool = False, esquema: dict | None = None,
          temperatura: float = 0.2) -> str:
    """esquema: un JSON Schema; Ollama obliga al modelo a responder con esa forma exacta."""
    cuerpo = {
        "model": config.MODELO_RESUMEN,
        "messages": mensajes,
        "stream": False,
        "options": {"num_ctx": 32768, "temperature": temperatura},
        # deja el modelo cargado un rato: la siguiente pregunta sobre la misma reunión sale más rápido
        "keep_alive": "30m",
    }
    if esquema:
        cuerpo["format"] = esquema
    elif como_json:
        cuerpo["format"] = "json"
    resp = httpx.post(f"{config.OLLAMA_URL}/api/chat", json=cuerpo, timeout=60 * 60)  # en CPU tarda minutos
    resp.raise_for_status()
    return resp.json()["message"]["content"].strip()


def liberar() -> None:
    """Le pide a Ollama que suelte el modelo del resumen (queda cargado media hora) antes de transcribir."""
    if not config.RESUMEN_ACTIVO:
        return
    try:
        httpx.post(f"{config.OLLAMA_URL}/api/generate", json={"model": config.MODELO_RESUMEN, "keep_alive": 0}, timeout=30)
    except Exception:  # si Ollama no responde se transcribe igual, solo con menos memoria libre
        pass


def resumir(segmentos: list[dict], plantilla: str | None = None, instrucciones: str | None = None,
            nombres: dict | None = None, apuntes: str = "") -> str:
    """apuntes: notas y momentos marcados por el usuario durante la grabación (van antes de la transcripción)."""
    p = PLANTILLAS.get(plantilla or PLANTILLA_DEFECTO, PLANTILLAS[PLANTILLA_DEFECTO])
    if p is PLANTILLAS["personalizada"]:
        pedido = (instrucciones or "").strip() or "Hacé un resumen útil con las secciones que creas convenientes."
        formato = f"Lo que te pide el usuario:\n{pedido}\n\nUsá títulos ## para cada sección."
    else:
        formato = "Escribí con exactamente estas secciones:\n\n" + p["secciones"]
    prompt = f"""Sos un asistente que prepara notas de reuniones de trabajo.
Abajo está la transcripción automática de una grabación. Puede tener errores de reconocimiento.
{_aviso_hablantes(segmentos)}
Escribí SIEMPRE en español, en Markdown. {formato}

No inventes nada que no esté en la transcripción.{apuntes}

TRANSCRIPCIÓN:
{_contexto(segmentos, nombres)}"""
    return _chat([{"role": "user", "content": prompt}])


# ---- Mapa mental ----------------------------------------------------------------------------

PROMPT_MAPA = """Armá un mapa mental de esta reunión a partir de sus notas.
Respondé SOLO con JSON, en español, con esta forma:
{"texto": "tema central en pocas palabras", "hijos": [
  {"texto": "rama principal", "hijos": [{"texto": "detalle", "hijos": []}]}
]}
Reglas: entre 4 y 7 ramas principales; como mucho 3 niveles debajo del tema central; cada texto de 2 a 10 palabras;
incluí montos, fechas y nombres concretos; no inventes nada.

TÍTULO: {titulo}

NOTAS:
{notas}"""


def _limpiar_nodo(nodo, nivel: int = 0) -> dict | None:
    if isinstance(nodo, str):
        nodo = {"texto": nodo}
    if not isinstance(nodo, dict):
        return None
    texto = str(nodo.get("texto") or nodo.get("text") or nodo.get("titulo") or "").strip()
    if not texto:
        return None
    hijos = nodo.get("hijos") or nodo.get("children") or []
    if not isinstance(hijos, list) or nivel >= 3:
        hijos = []
    limpios = [h for h in (_limpiar_nodo(h, nivel + 1) for h in hijos[:10]) if h]
    return {"texto": texto[:120], "hijos": limpios}


def mapa_mental(titulo: str, notas: str) -> dict | None:
    """Devuelve el árbol del mapa mental, o None si el modelo no devolvió algo usable."""
    crudo = _chat([{"role": "user", "content": PROMPT_MAPA.replace("{titulo}", titulo).replace("{notas}", notas[:20_000])}],
                  como_json=True)
    try:
        arbol = _limpiar_nodo(json.loads(crudo))
    except json.JSONDecodeError:
        return None
    return arbol if arbol and arbol["hijos"] else None


# ---- Preguntarle a la grabación -------------------------------------------------------------

def responder(reunion: dict, historial: list[dict], pregunta: str) -> str:
    """historial: preguntas anteriores ya respondidas [{"pregunta", "respuesta"}], para seguir la charla."""
    contexto = f"""Vas a responder preguntas sobre esta grabación, usando solo lo que dice la transcripción.
{_aviso_hablantes(reunion["segmentos"])}
Respondé en español, claro y corto. Cuando sirva, indicá la hora entre corchetes, como [12:34], de donde sale la respuesta.
Si la respuesta no está en la transcripción, decilo; no inventes.

TÍTULO: {reunion["titulo"]}

TRANSCRIPCIÓN:
{_contexto(reunion["segmentos"], reunion.get("hablantes"))}"""
    # La transcripción va siempre primero e igual: Ollama reusa lo ya leído y las preguntas que
    # siguen sobre la misma reunión salen mucho más rápido que la primera.
    mensajes = [{"role": "system", "content": contexto}]
    for h in historial[-6:]:
        mensajes += [{"role": "user", "content": h["pregunta"]}, {"role": "assistant", "content": h["respuesta"]}]
    mensajes.append({"role": "user", "content": pregunta})
    return _chat(mensajes)


def disponible() -> bool:
    try:
        r = httpx.get(f"{config.OLLAMA_URL}/api/tags", timeout=3)
        nombres = {m["name"] for m in r.json().get("models", [])}
        return config.MODELO_RESUMEN in nombres or f"{config.MODELO_RESUMEN}:latest" in nombres
    except Exception:
        return False
