"""Ciclo de trabajo: busca audios nuevos (Plaud y carpeta del celular), los transcribe y los resume."""
import logging
import threading
import time
from pathlib import Path

from . import config, db, plaud, resumen
from .transcribir import transcribir

log = logging.getLogger("procesar")

EXTENSIONES = {".ogg", ".opus", ".mp3", ".m4a", ".wav", ".aac", ".flac", ".wma", ".webm", ".mp4", ".amr", ".3gp", ".caf"}
DURACION_MINIMA_SEG = 5  # Plaud a veces crea grabaciones de 1 segundo al tocar el botón sin querer

estado = {"ultima_revision": None, "ultimo_error": None, "trabajando_en": None}
_despertar = threading.Event()


def avisar_trabajo_nuevo() -> None:
    _despertar.set()


def buscar_en_plaud(u: dict) -> None:
    if not plaud.conectado(u["usuario"]):
        return
    for g in plaud.grabaciones_recientes(u["usuario"]):
        if db.existe(f"plaud:{u['id']}:{g.id}"):
            continue
        if g.duracion_seg is not None and g.duracion_seg < DURACION_MINIMA_SEG:
            continue
        log.info("Grabación nueva en el Plaud de %s: %s", u["usuario"], g.titulo)
        db.crear(u["id"], "plaud", f"plaud:{u['id']}:{g.id}", g.titulo, g.grabada_en, g.duracion_seg, None)


def carpeta_de(usuario: str) -> Path:
    """Cada usuario tiene su carpeta para tirar audios: datos/celular/<usuario>."""
    carpeta = config.CARPETA_CELULAR / usuario.lower()
    carpeta.mkdir(parents=True, exist_ok=True)
    return carpeta


def buscar_en_carpeta(u: dict) -> None:
    for ruta in sorted(carpeta_de(u["usuario"]).rglob("*")):
        if ruta.suffix.lower() not in EXTENSIONES or db.existe(f"archivo:{ruta}"):
            continue
        tam = ruta.stat().st_size
        time.sleep(3)
        if tam == 0 or ruta.stat().st_size != tam:  # todavía se está copiando
            continue
        log.info("Audio nuevo en la carpeta de %s: %s", u["usuario"], ruta.name)
        db.crear(u["id"], "celular", f"archivo:{ruta}", ruta.stem, None, None, str(ruta))


def _borrada(id_: int) -> bool:
    """Si la borraron desde la app mientras se procesaba, no hay que revivirla."""
    datos = db.obtener(id_)
    return not datos or datos["estado"] == "borrada"


def procesar(fila) -> None:
    id_ = fila["id"]
    estado["trabajando_en"] = fila["titulo"]
    try:
        audio = fila["archivo_audio"]
        if not audio:
            db.actualizar(id_, estado="descargando")
            usuario = next((u["usuario"] for u in db.usuarios() if u["id"] == fila["usuario_id"]), None)
            if not usuario:
                raise RuntimeError("La reunión no tiene usuario")
            plaud_id = fila["origen_id"].split(":", 2)[-1]
            g = plaud.Grabacion(plaud_id, fila["titulo"], fila["grabada_en"], fila["duracion_seg"])
            audio = str(plaud.bajar(usuario, g))
            db.actualizar(id_, archivo_audio=audio)

        db.actualizar(id_, estado="transcribiendo", error=None)
        inicio = time.time()
        segmentos, idioma, duracion = transcribir(Path(audio))
        if _borrada(id_):
            return
        db.actualizar(id_, segmentos=segmentos, idioma=idioma, duracion_seg=int(duracion),
                      estado="resumiendo" if config.RESUMEN_ACTIVO else "listo")
        log.info("Transcrita %s en %.0f s", fila["titulo"], time.time() - inicio)

        if config.RESUMEN_ACTIVO and segmentos:
            if resumen.disponible():
                texto = resumen.resumir(segmentos)
                if not _borrada(id_):
                    db.actualizar(id_, resumen=texto, estado="listo")
            else:
                db.actualizar(id_, estado="listo", error=f"Sin resumen: Ollama o el modelo {config.MODELO_RESUMEN} no está disponible")
        else:
            db.actualizar(id_, estado="listo")
    except Exception as e:
        log.exception("Error procesando %s", fila["titulo"])
        db.actualizar(id_, estado="error", error=str(e)[:1000])
    finally:
        estado["trabajando_en"] = None


def ciclo() -> None:
    """Corre para siempre en un hilo aparte."""
    # Lo que quedó a medias si el server se apagó vuelve a empezar
    for fila in db.pendientes():
        if fila["estado"] != "pendiente":
            db.actualizar(fila["id"], estado="pendiente")
    while True:
        errores = []
        for u in db.usuarios():
            try:
                if config.PLAUD_ACTIVO:
                    buscar_en_plaud(u)
                buscar_en_carpeta(u)
            except Exception as e:
                log.warning("No pude revisar audios nuevos de %s: %s", u["usuario"], e)
                errores.append(f"{u['usuario']}: {e}")
        estado["ultimo_error"] = "; ".join(errores) or None
        estado["ultima_revision"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        for fila in db.pendientes():
            procesar(fila)
        _despertar.wait(config.MINUTOS_ENTRE_REVISIONES * 60)
        _despertar.clear()
