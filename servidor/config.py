"""Configuración leída de variables de entorno o del archivo .env en la carpeta del proyecto."""
import os
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent


def _cargar_env() -> None:
    archivo = RAIZ / ".env"
    if not archivo.exists():
        return
    for linea in archivo.read_text(encoding="utf-8").splitlines():
        linea = linea.strip()
        if not linea or linea.startswith("#") or "=" not in linea:
            continue
        clave, valor = linea.split("=", 1)
        os.environ.setdefault(clave.strip(), valor.strip().strip('"'))


_cargar_env()


def _ruta(nombre: str, defecto: str) -> Path:
    p = Path(os.environ.get(nombre, defecto))
    return p if p.is_absolute() else RAIZ / p


DATOS = _ruta("DATOS", "datos")
AUDIOS = DATOS / "audios"
BASE = DATOS / "reuniones.db"
CARPETA_CELULAR = _ruta("CARPETA_CELULAR", "datos/celular")

PUERTO = int(os.environ.get("PUERTO", "8750"))
HOST = os.environ.get("HOST", "127.0.0.1")

MODELO_WHISPER = os.environ.get("MODELO_WHISPER", "small")
IDIOMA = os.environ.get("IDIOMA") or None

PLAUD_ACTIVO = os.environ.get("PLAUD_ACTIVO", "si").lower() in ("si", "sí", "1", "true", "yes")
PLAUD_DIAS = int(os.environ.get("PLAUD_DIAS", "14"))
MINUTOS_ENTRE_REVISIONES = float(os.environ.get("MINUTOS_ENTRE_REVISIONES", "10"))

RESUMEN_ACTIVO = os.environ.get("RESUMEN_ACTIVO", "si").lower() in ("si", "sí", "1", "true", "yes")
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
MODELO_RESUMEN = os.environ.get("MODELO_RESUMEN", "qwen2.5:7b")

for carpeta in (DATOS, AUDIOS, CARPETA_CELULAR):
    carpeta.mkdir(parents=True, exist_ok=True)

# Separar quién habla: "si" o "no". UMBRAL_HABLANTES más bajo = encuentra más personas distintas.
HABLANTES_ACTIVO = os.environ.get("HABLANTES_ACTIVO", "si").lower() in ("si", "sí", "1", "true", "yes")
UMBRAL_HABLANTES = float(os.environ.get("UMBRAL_HABLANTES", "0.7"))

# Sacar tareas, decisiones, preguntas abiertas, fechas, capítulos y datos de la obra de cada grabación.
# Suma unos minutos por reunión en un procesador sin tarjeta de video. "no" para apagarlo.
PUNTOS_ACTIVO = os.environ.get("PUNTOS_ACTIVO", "si").lower() in ("si", "sí", "1", "true", "yes")
