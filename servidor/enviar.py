"""Manda cada clase ya transcrita a la app de estudio (texto y resumen; el audio no sale del server).

Está apagado hasta que el .env tenga ESTUDIO_URL, ESTUDIO_CLAVE y ESTUDIO_USUARIO. Solo se mandan las grabaciones
de ese usuario: las de los demás no salen nunca. Corre en su propio hilo, así que si la app de estudio no contesta,
el server sigue transcribiendo igual y lo vuelve a intentar más tarde.

La app de estudio recibe un POST con JSON (ver `armar`). El mismo "id" puede llegar más de una vez, por ejemplo si
se corrige el texto o se rehace el resumen: tiene que reemplazar lo anterior y contestar 2xx.
"""
import hashlib
import json
import logging
import time
from urllib.parse import urlsplit

import httpx

from . import config, db

log = logging.getLogger("enviar")

SEGUNDOS_ENTRE_VUELTAS = 60
ESPERA_MAXIMA_SEG = 3600


def problema_de_configuracion() -> str | None:
    """Por qué no se puede mandar, o None si está todo bien."""
    faltan = [n for n in ("ESTUDIO_URL", "ESTUDIO_CLAVE", "ESTUDIO_USUARIO") if not getattr(config, n)]
    if faltan:
        return "falta " + ", ".join(faltan)
    try:
        url = urlsplit(config.ESTUDIO_URL)
        local = url.hostname in ("127.0.0.1", "localhost")
    except ValueError:
        return "ESTUDIO_URL no es una dirección válida"
    if not url.hostname or not (url.scheme == "https" or (url.scheme == "http" and local)):
        return "ESTUDIO_URL tiene que empezar con https://"
    if not db.usuario_por_nombre(config.ESTUDIO_USUARIO):
        return f"no existe el usuario '{config.ESTUDIO_USUARIO}'"
    return None


def armar(d: dict) -> dict:
    """Lo que recibe la app de estudio."""
    nombres = d["hablantes"]
    return {
        "version": 1,
        "id": f"transcribir-{d['id']}",
        "titulo": d["titulo"],
        "grabada_en": d["grabada_en"] or d["creada_en"],
        "duracion_seg": d["duracion_seg"],
        "idioma": d["idioma"],
        "resumen": d["resumen"],
        "segmentos": [{
            "inicio": s.get("inicio"), "fin": s.get("fin"), "texto": s["texto"],
            "hablante": None if s.get("hablante") is None
            else nombres.get(str(s["hablante"])) or f"Persona {int(s['hablante']) + 1}",
        } for s in d["segmentos"]],
    }


def enviar_pendientes(ahora: float | None = None) -> int:
    """Manda lo nuevo o cambiado. Devuelve cuántas clases mandó."""
    ahora = time.time() if ahora is None else ahora
    usuario = db.usuario_por_nombre(config.ESTUDIO_USUARIO)
    if not usuario:
        return 0
    enviadas = 0
    for p in db.envios_pendientes(usuario["id"], ahora):
        d = db.obtener(p["id"])
        if not d or d["estado"] != "listo" or d["usuario_id"] != usuario["id"]:
            continue
        try:
            cuerpo = json.dumps(armar(d), ensure_ascii=False, allow_nan=False).encode()
            huella = hashlib.sha256(cuerpo).hexdigest()
            if huella != p["huella"]:  # si solo cambió algo que no se manda (una marca, por ejemplo), no se repite
                r = httpx.post(config.ESTUDIO_URL, content=cuerpo, timeout=60, headers={
                    "Authorization": f"Bearer {config.ESTUDIO_CLAVE}", "Content-Type": "application/json"})
                if not r.is_success:
                    raise RuntimeError(f"la app de estudio contestó {r.status_code}")
                enviadas += 1
                log.info("Mandada a la app de estudio: %s", d["titulo"])
            db.envio_hecho(d["id"], d["actualizada_en"], huella)
        except Exception as e:
            intentos = p["intentos"] + 1
            espera = min(ESPERA_MAXIMA_SEG, 60 * 2 ** min(intentos - 1, 6))
            db.envio_fallido(d["id"], intentos, ahora + espera)
            log.warning("No pude mandar %s a la app de estudio (pruebo de nuevo en %s min): %s",
                        d["titulo"], espera // 60, e)
    return enviadas


def ciclo() -> None:
    """Corre para siempre en un hilo aparte."""
    avisado = None
    while True:
        try:
            problema = problema_de_configuracion()
            if problema and problema != avisado:
                log.warning("No mando clases a la app de estudio: %s", problema)
            avisado = problema
            if not problema:
                enviar_pendientes()
        except Exception:  # este hilo no se puede morir
            log.exception("Falló una vuelta de envíos; sigo en la próxima")
        time.sleep(SEGUNDOS_ENTRE_VUELTAS)
