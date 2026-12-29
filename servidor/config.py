"""Configuración leída de variables de entorno o del archivo .env en la carpeta del proyecto."""
import os
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent

# Las variables como estaban antes de leer el .env. El vigilante se las pasa al server, así cada vez que lo arranca
# el server lee el .env de nuevo; si no, un cambio en el .env no se tomaba hasta reiniciar también el vigilante.
ENTORNO_ORIGINAL = dict(os.environ)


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

# Separar quién habla: "si" o "no". Cuántas personas hay lo descubre solo.
HABLANTES_ACTIVO = os.environ.get("HABLANTES_ACTIVO", "si").lower() in ("si", "sí", "1", "true", "yes")

# Sacar tareas, decisiones, preguntas abiertas, fechas, capítulos y datos de la obra de cada grabación.
# Suma unos minutos por reunión en un procesador sin tarjeta de video. "no" para apagarlo.
PUNTOS_ACTIVO = os.environ.get("PUNTOS_ACTIVO", "si").lower() in ("si", "sí", "1", "true", "yes")

# Recordar las voces: cuando nombrás a alguien en la app, lo reconoce solo en las grabaciones siguientes.
# UMBRAL_VOZ más alto = solo pone el nombre si está muy seguro.
RECORDAR_VOCES = os.environ.get("RECORDAR_VOCES", "si").lower() in ("si", "sí", "1", "true", "yes")
UMBRAL_VOZ = float(os.environ.get("UMBRAL_VOZ", "0.6"))

# Limpieza del audio antes de transcribir (filtro de graves y volumen parejo). QUITAR_RUIDO solo si el audio es malo.
LIMPIAR_AUDIO = os.environ.get("LIMPIAR_AUDIO", "si").lower() in ("si", "sí", "1", "true", "yes")
QUITAR_RUIDO = os.environ.get("QUITAR_RUIDO", "no").lower() in ("si", "sí", "1", "true", "yes")

# Borrar el audio (no el texto) de las reuniones con más de tantos días. 0 = nunca.
DIAS_GUARDAR_AUDIO = int(os.environ.get("DIAS_GUARDAR_AUDIO", "0"))

# App de estudio: a dónde mandar las clases ya transcritas, con qué clave y de qué usuario. Vacío = no se manda nada.
ESTUDIO_URL = os.environ.get("ESTUDIO_URL", "").strip()
ESTUDIO_CLAVE = os.environ.get("ESTUDIO_CLAVE", "").strip()
ESTUDIO_USUARIO = os.environ.get("ESTUDIO_USUARIO", "").strip()

FOTOS = DATOS / "fotos"
FOTOS.mkdir(parents=True, exist_ok=True)

# Tamaño máximo de un audio o video subido desde la app, en MB (una reunión de 3 horas pesa unos 100 MB).
MAX_SUBIDA_MB = int(os.environ.get("MAX_SUBIDA_MB", "2048"))

# Cuántos núcleos del procesador usan Whisper y el separador de voces. 0 = lo decide solo: los núcleos reales
# de la máquina (la mitad de los que muestra Windows, que cuenta doble), y nunca menos de 4.
_nucleos = os.cpu_count() or 4
HILOS = int(os.environ.get("HILOS", "0")) or (_nucleos if _nucleos <= 4 else max(4, _nucleos // 2))

# Modo rápido de Whisper: transcribe varios pedazos del audio a la vez y tarda más o menos la mitad.
# Viene apagado porque en la prueba (10 minutos de conversación) se salteó cerca del 3 % de las palabras.
WHISPER_RAPIDO = os.environ.get("WHISPER_RAPIDO", "no").lower() in ("si", "sí", "1", "true", "yes")
