"""Ciclo de trabajo: busca audios nuevos (Plaud y carpeta del celular), los transcribe y los resume."""
import logging
import threading
import time
from pathlib import Path

from . import config, db, extraer, hablantes as voces, plaud, preguntar_todo, resumen, vocabulario
from .transcribir import liberar, transcribir

log = logging.getLogger("procesar")

EXTENSIONES = {".ogg", ".opus", ".mp3", ".m4a", ".wav", ".aac", ".flac", ".wma", ".webm", ".mp4", ".amr", ".3gp", ".caf"}
DURACION_MINIMA_SEG = 5  # Plaud a veces crea grabaciones de 1 segundo al tocar el botón sin querer

estado = {"ultima_revision": None, "ultimo_error": None, "trabajando_en": None}
_despertar = threading.Event()


def avisar_trabajo_nuevo() -> None:
    _despertar.set()


_avisado_sin_plaud: set[str] = set()


def buscar_en_plaud(u: dict) -> None:
    if not plaud.conectado(u["usuario"]):
        if u["usuario"] not in _avisado_sin_plaud:  # una vez por arranque, para no llenar el registro
            _avisado_sin_plaud.add(u["usuario"])
            log.warning("%s no tiene Plaud conectado: no bajo sus grabaciones. En el server corré: "
                        "python -m servidor.usuarios plaud %s", u["usuario"], u["usuario"])
        return
    _avisado_sin_plaud.discard(u["usuario"])
    grabaciones = plaud.grabaciones_recientes(u["usuario"])
    nuevas = 0
    for g in grabaciones:
        if db.existe(f"plaud:{u['id']}:{g.id}"):
            continue
        if g.duracion_seg is not None and g.duracion_seg < DURACION_MINIMA_SEG:
            continue
        log.info("Grabación nueva en el Plaud de %s: %s", u["usuario"], g.titulo)
        db.crear(u["id"], "plaud", f"plaud:{u['id']}:{g.id}", g.titulo, g.grabada_en, g.duracion_seg, None)
        nuevas += 1
    log.info("Revisé el Plaud de %s: %s grabaciones de los últimos %s días, %s nuevas",
             u["usuario"], len(grabaciones), config.PLAUD_DIAS, nuevas)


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
    d = db.dueno(id_)
    return not d or d[1] == "borrada"


def solo_resumen(fila) -> bool:
    """Ya está transcrita y solo hay que (re)hacer el resumen, p. ej. al cambiar de plantilla."""
    return fila["estado"] == "resumiendo" and bool(fila["segmentos"]) and fila["segmentos"] != "[]"


def resumir(id_: int) -> None:
    """Resumen con la plantilla elegida y, a partir de él, el mapa mental."""
    d = db.obtener(id_)
    if not d or not d["segmentos"]:
        db.actualizar(id_, estado="listo")
        return
    if not resumen.disponible():
        db.actualizar(id_, estado="listo", error=f"Sin resumen: Ollama o el modelo {config.MODELO_RESUMEN} no está disponible")
        return
    texto = resumen.resumir(d["segmentos"], d["plantilla"], d["instrucciones"], d["hablantes"], apuntes(d))
    if _borrada(id_):
        return
    db.actualizar(id_, resumen=texto)
    try:
        mapa = resumen.mapa_mental(d["titulo"], texto)
    except Exception:
        log.exception("No se pudo armar el mapa mental de %s", d["titulo"])
        mapa = None
    if _borrada(id_):
        return
    db.actualizar(id_, mapa=mapa)
    # Los puntos clave se sacan solos la primera vez (o al volver a transcribir). Al cambiar de
    # plantilla no se rehacen: se conservan las tareas ya tildadas. Se pueden rehacer desde la app.
    if config.PUNTOS_ACTIVO and d["puntos_estado"] is None:
        extraer.procesar(id_)
    if not _borrada(id_):
        db.actualizar(id_, estado="listo", error=None)


def apuntes(d: dict) -> str:
    """Notas y momentos marcados por el usuario, para que el resumen los tenga en cuenta."""
    partes = []
    cliente = db.cliente(d.get("cliente_id"), d.get("usuario_id")) if d.get("cliente_id") else None
    if cliente and (cliente.get("instrucciones") or "").strip():
        partes.append(f"INSTRUCCIONES PARA LAS REUNIONES CON {cliente['nombre'].upper()} (seguilas):\n"
                      + cliente["instrucciones"].strip()[:2000])
    if (d.get("notas") or "").strip():
        partes.append("NOTAS QUE ESCRIBIÓ EL USUARIO (son confiables; usalas para completar y corregir nombres):\n"
                      + d["notas"].strip()[:3000])
    if d.get("marcas"):
        partes.append("MOMENTOS QUE EL USUARIO MARCÓ COMO IMPORTANTES (dales prioridad):\n" + "\n".join(
            f"- [{resumen.marca(m['seg'])}]" + (f" {m['nota']}" if m.get("nota") else "") for m in d["marcas"][:40]))
    return ("\n\n" + "\n\n".join(partes)) if partes else ""


def ajustes_de_transcripcion(fila) -> tuple[str | None, str | None, list[dict]]:
    """(idioma, palabras para Whisper, correcciones) según el vocabulario del usuario y el cliente de la reunión."""
    vocab = db.vocabulario(fila["usuario_id"])
    cliente = db.cliente(fila["cliente_id"], fila["usuario_id"]) or {}
    return cliente.get("idioma") or None, vocabulario.pista(vocab["palabras"], cliente.get("palabras")), vocab["reemplazos"]


def procesar(fila) -> None:
    id_ = fila["id"]
    estado["trabajando_en"] = fila["titulo"]
    try:
        if solo_resumen(fila):
            resumir(id_)
            return

        audio = fila["archivo_audio"]
        if audio and fila["origen"] == "plaud" and not Path(audio).exists():
            audio = None  # el audio de Plaud ya no está en el disco: se vuelve a bajar
        if not audio:
            db.actualizar(id_, estado="descargando")
            usuario = next((u["usuario"] for u in db.usuarios() if u["id"] == fila["usuario_id"]), None)
            if not usuario:
                raise RuntimeError("La reunión no tiene usuario")
            plaud_id = fila["origen_id"].split(":", 2)[-1]
            g = plaud.Grabacion(plaud_id, fila["titulo"], fila["grabada_en"], fila["duracion_seg"])
            log.info("Bajando de Plaud: %s", fila["titulo"])
            audio = str(plaud.bajar(usuario, g))
            db.actualizar(id_, archivo_audio=audio)

        db.actualizar(id_, estado="transcribiendo", error=None)
        log.info("Transcribiendo: %s (en un procesador sin tarjeta de video tarda más o menos lo que dura el audio)",
                 fila["titulo"])
        inicio = time.time()
        idioma_fijo, palabras, reemplazos = ajustes_de_transcripcion(fila)
        huellas: dict = {}
        resumen.liberar()  # que Whisper y el modelo del resumen no ocupen la memoria a la vez
        try:
            segmentos, idioma, duracion = transcribir(Path(audio), fila["personas"], idioma_fijo, palabras, huellas)
        finally:
            liberar()
        segmentos, _ = vocabulario.corregir_segmentos(segmentos, reemplazos)
        # Las voces que ya conoce (porque les pusiste nombre antes) salen con su nombre
        nombres = voces.reconocer(huellas, db.voces_conocidas(fila["usuario_id"]), config.UMBRAL_VOZ) if huellas else {}
        if _borrada(id_):
            return
        # Al volver a transcribir, los nombres puestos a mano ya no corresponden a las mismas voces
        db.actualizar(id_, segmentos=segmentos, idioma=idioma, duracion_seg=int(duracion), hablantes=nombres or None,
                      voces=huellas or None,
                      mapa=None, puntos_estado=None, estado="resumiendo" if config.RESUMEN_ACTIVO else "listo")
        log.info("Transcrita %s en %.0f s", fila["titulo"], time.time() - inicio)

        if config.RESUMEN_ACTIVO and segmentos:
            resumir(id_)
        else:
            db.actualizar(id_, estado="listo")
    except Exception as e:
        log.exception("Error procesando %s", fila["titulo"])
        error = str(e)
        if "Could not find module" in error or "DLL load failed" in error:
            error = ("A Windows le falta una pieza de Microsoft Visual C++ para transcribir. El server la instala solo al "
                     "actualizarse y vuelve a intentar esta grabación al reiniciar. Detalle: " + error)
        db.actualizar(id_, estado="error", error=error[:1000])
    finally:
        estado["trabajando_en"] = None


# ---- Preguntas a una grabación: van en su propio hilo para no esperar a que termine la cola ----

_hay_preguntas = threading.Event()


def avisar_pregunta() -> None:
    _hay_preguntas.set()


def ciclo_preguntas() -> None:
    for p in db.preguntas_pendientes():
        if p["estado"] == "pensando":
            db.actualizar_pregunta(p["id"], estado="pendiente")
    for p in db.preguntas_generales_pendientes():
        if p["estado"] == "pensando":
            db.actualizar_pregunta_general(p["id"], estado="pendiente")
    while True:
        try:
            responder_pendientes()
        except Exception:  # pase lo que pase, este hilo no se puede morir: sin él nadie responde preguntas
            log.exception("Falló una vuelta de preguntas; sigo en la próxima")
        _hay_preguntas.wait(60)
        _hay_preguntas.clear()


def responder_pendientes() -> None:
    for p in db.preguntas_pendientes():
        d = db.obtener(p["reunion_id"])
        if not d or d["estado"] == "borrada":
            continue
        db.actualizar_pregunta(p["id"], estado="pensando")
        try:
            if not resumen.disponible():
                raise RuntimeError(f"Ollama o el modelo {config.MODELO_RESUMEN} no está disponible")
            anteriores = [q for q in db.preguntas(d["id"]) if q["estado"] == "listo" and q["id"] < p["id"]]
            respuesta = resumen.responder(d, anteriores, p["pregunta"])
            db.actualizar_pregunta(p["id"], respuesta=respuesta, estado="listo")
        except Exception as e:
            log.exception("No se pudo responder la pregunta %s", p["id"])
            db.actualizar_pregunta(p["id"], respuesta=f"No se pudo responder: {e}"[:1000], estado="error")
    for p in db.preguntas_generales_pendientes():
        db.actualizar_pregunta_general(p["id"], estado="pensando")
        try:
            if not resumen.disponible():
                raise RuntimeError(f"Ollama o el modelo {config.MODELO_RESUMEN} no está disponible")
            respuesta, fuentes = preguntar_todo.responder(p["usuario_id"], p["pregunta"])
            db.actualizar_pregunta_general(p["id"], respuesta=respuesta, fuentes=fuentes, estado="listo")
        except Exception as e:
            log.exception("No se pudo responder la pregunta general %s", p["id"])
            db.actualizar_pregunta_general(p["id"], respuesta=f"No se pudo responder: {e}"[:1000], estado="error")


_limpieza = {"ultima": 0.0}


def borrar_audio(id_: int, ruta: str | None) -> bool:
    """Borra el audio de una reunión y se queda con el texto. Solo toca archivos de datos/audios:
    lo que tiraste en tu carpeta del celular no se borra. Devuelve si lo borró."""
    copia_para_iphone(id_).unlink(missing_ok=True)
    if not ruta:
        return False
    archivo = Path(ruta)
    if not archivo.resolve().is_relative_to(config.AUDIOS.resolve()):
        return False
    archivo.unlink(missing_ok=True)
    archivo.with_name(archivo.name + ".m4a").unlink(missing_ok=True)  # la copia para el iPhone (versiones anteriores)
    db.actualizar(id_, archivo_audio=None)
    return True


def copia_para_iphone(id_: int) -> Path:
    """Dónde se guarda el audio de una reunión convertido a M4A para que el iPhone lo pueda reproducir."""
    return config.AUDIOS / f"iphone_{id_}.m4a"


def borrar_audios_viejos(dias: int) -> int:
    borrados = sum(borrar_audio(r["id"], r["archivo_audio"]) for r in db.audios_viejos(dias))
    if borrados:
        log.info("Borrados %s audios de más de %s días (el texto queda)", borrados, dias)
    return borrados


def ciclo() -> None:
    """Corre para siempre en un hilo aparte."""
    # Las que fallaron porque a Windows le faltaba una DLL (ya resuelto con msvc-runtime) se vuelven a intentar
    for fila in db.con_error_de_dll():
        log.info("Vuelvo a intentar %s (antes falló por una DLL que faltaba)", fila["titulo"])
        db.actualizar(fila["id"], estado="pendiente", error=None)
    # Lo que quedó a medias si el server se apagó vuelve a empezar
    for fila in db.pendientes():
        if fila["estado"] != "pendiente" and not solo_resumen(fila):
            db.actualizar(fila["id"], estado="pendiente")
    while True:
        try:
            una_vuelta()
        except Exception as e:  # pase lo que pase, este hilo no se puede morir: sin él no se transcribe nada más
            log.exception("Falló una vuelta del ciclo de trabajo; sigo en la próxima")
            estado["ultimo_error"] = f"Falló una revisión: {e}"[:300]
            estado["trabajando_en"] = None
        _despertar.wait(config.MINUTOS_ENTRE_REVISIONES * 60)
        _despertar.clear()


def una_vuelta() -> None:
    """Una revisión completa: busca audios nuevos, procesa la cola y limpia lo viejo."""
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
    cola = db.pendientes()
    if cola:
        log.info("%s grabación(es) para procesar", len(cola))
    for fila in cola:
        procesar(fila)
    for id_ in db.pendientes_de_puntos():  # pedidos de "volver a sacar los puntos clave"
        if resumen.disponible():
            estado["trabajando_en"] = "Puntos clave"
            try:
                extraer.procesar(id_)
            finally:
                estado["trabajando_en"] = None
        else:
            db.actualizar(id_, puntos_estado="error")
    if config.DIAS_GUARDAR_AUDIO > 0 and time.time() - _limpieza["ultima"] > 24 * 3600:
        _limpieza["ultima"] = time.time()
        borrar_audios_viejos(config.DIAS_GUARDAR_AUDIO)
