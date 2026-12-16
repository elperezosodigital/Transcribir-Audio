"""Resumen y notas de reunión con un modelo local de Ollama (gratis, corre en el server)."""
import httpx

from . import config
from .transcribir import como_texto

PROMPT = """Sos un asistente que prepara notas de reuniones con clientes.
Abajo está la transcripción automática de una reunión. Puede tener errores de reconocimiento y no dice quién habla.
Escribí SIEMPRE en español, en Markdown, con exactamente estas secciones:

## Resumen
Un párrafo de 4 a 6 oraciones: de qué se trató y en qué quedaron.

## Temas tratados
Viñetas cortas, en el orden en que salieron.

## Decisiones y acuerdos
Viñetas. Incluí montos, fechas y medidas tal como se dijeron. Si no hubo, escribí "Ninguna clara".

## Tareas pendientes
Viñetas con formato "**Quién**: qué, para cuándo" (poné "sin fecha" o "no queda claro quién" si no se dijo).

## Dudas o puntos a confirmar
Cosas que quedaron abiertas o que la transcripción no deja clara.

No inventes nada que no esté en la transcripción.

TRANSCRIPCIÓN:
"""

# Los modelos chicos rinden mejor con textos acotados; una reunión de 1 hora entra de sobra.
MAX_CARACTERES = 60_000


def resumir(segmentos: list[dict]) -> str:
    texto = como_texto(segmentos)
    if len(texto) > MAX_CARACTERES:
        texto = texto[:MAX_CARACTERES] + "\n[... transcripción recortada para el resumen ...]"
    resp = httpx.post(
        f"{config.OLLAMA_URL}/api/chat",
        json={
            "model": config.MODELO_RESUMEN,
            "messages": [{"role": "user", "content": PROMPT + texto}],
            "stream": False,
            "options": {"num_ctx": 32768, "temperature": 0.2},
        },
        timeout=60 * 60,  # en CPU puede tardar varios minutos
    )
    resp.raise_for_status()
    return resp.json()["message"]["content"].strip()


def disponible() -> bool:
    try:
        r = httpx.get(f"{config.OLLAMA_URL}/api/tags", timeout=3)
        nombres = {m["name"] for m in r.json().get("models", [])}
        return config.MODELO_RESUMEN in nombres or f"{config.MODELO_RESUMEN}:latest" in nombres
    except Exception:
        return False
