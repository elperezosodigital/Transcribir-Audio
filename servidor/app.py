"""API para la app de iPhone + arranque del ciclo de trabajo.

Iniciar:  python -m servidor.app
"""
import hashlib
import json
import logging
import math
import os
import re
import secrets
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from urllib.parse import quote
from typing import Annotated

import uvicorn
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from pydantic import BaseModel
from starlette.middleware.gzip import GZipMiddleware

from . import (buscar as buscador, config, db, exportar, hablantes, plaud, plaud_conexion, procesar, resumen, vigilante,
               vocabulario)
from .transcribir import como_srt

log = logging.getLogger("app")
# Sin las páginas de documentación (/docs, /redoc, /openapi.json): le mostrarían a cualquiera, sin sesión, todo lo
# que sabe hacer el server. La lista de funciones está en el README.
app = FastAPI(title="Transcribir Audio", version="1.0", docs_url=None, redoc_url=None, openapi_url=None)

MAX_CUERPO = 1 << 20  # 1 MB alcanza y sobra para cualquier pedido que no sea subir un archivo
MAX_PEDAZO = 32 << 20  # cada pedazo de una subida (la app los manda de 16 MB; Cloudflare no deja pasar de 100 MB)


class LimiteDeTamano:
    """Corta los pedidos demasiado grandes antes de leerlos enteros (para que nadie llene la memoria o el disco)."""

    def __init__(self, app_):
        self.app = app_

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        cabeceras = dict(scope["headers"])
        es_archivo = cabeceras.get(b"content-type", b"").startswith(b"multipart/form-data")
        if scope["method"] == "PUT" and scope["path"].startswith("/api/subidas/"):
            tope = MAX_PEDAZO
        else:
            tope = (config.MAX_SUBIDA_MB << 20) + MAX_CUERPO if es_archivo else MAX_CUERPO
        try:
            declarado = int(cabeceras.get(b"content-length", b"0"))
        except ValueError:
            declarado = 0
        recibido = 0

        async def recibir():
            nonlocal recibido
            mensaje = await receive()
            if mensaje["type"] == "http.request":
                recibido += len(mensaje.get("body", b""))
                if recibido > tope:
                    raise HTTPException(413, "El pedido es demasiado grande")
            return mensaje

        if declarado > tope:
            respuesta = JSONResponse({"detail": "El pedido es demasiado grande"}, status_code=413)
            return await respuesta(scope, receive, send)
        await self.app(scope, recibir, send)


# Comprime las respuestas (la transcripción de una reunión larga pesa varias veces menos por la red)
app.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=4)
app.add_middleware(LimiteDeTamano)


@app.exception_handler(OverflowError)
def numero_fuera_de_rango(request: Request, exc: OverflowError):
    """Un id tan grande que no entra en la base: para el que pregunta, simplemente no existe."""
    return JSONResponse({"detail": "No existe"}, status_code=404)


def rapido(datos, pedido: Request | None = None) -> Response:
    """Respuesta JSON armada directo (sin la conversión genérica de FastAPI, que es lenta con listas grandes).
    Con `pedido`, si la app ya tiene esta misma respuesta guardada se contesta 304 sin mandar nada."""
    cuerpo = datos if isinstance(datos, bytes) else json.dumps(
        datos, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    if pedido is None:
        return Response(cuerpo, media_type="application/json")
    etag = '"' + hashlib.blake2b(cuerpo, digest_size=12).hexdigest() + '"'
    cabeceras = {"ETag": etag, "Cache-Control": "private, no-cache"}
    if etag in pedido.headers.get("if-none-match", ""):
        return Response(status_code=304, headers=cabeceras)
    return Response(cuerpo, media_type="application/json", headers=cabeceras)


def _finito(valor: float | None) -> float | None:
    """None si no es un número de verdad (infinito o NaN): guardados, rompen la respuesta de toda la reunión."""
    return valor if valor is not None and math.isfinite(valor) else None


def _token(authorization: str) -> str:
    return authorization.removeprefix("Bearer ").strip()


def autorizar(authorization: str = Header(default="")) -> dict:
    """Devuelve el usuario dueño del token de sesión."""
    token = _token(authorization)
    usuario = db.usuario_por_token(token) if token else None
    if not usuario:
        raise HTTPException(401, "Sesión vencida o inválida. Volvé a iniciar sesión.")
    return usuario


Usuario = Annotated[dict, Depends(autorizar)]


def solo_admin(usuario: Usuario) -> dict:
    if not usuario["es_admin"]:
        raise HTTPException(403, "Solo el administrador puede hacer esto")
    return usuario


Admin = Annotated[dict, Depends(solo_admin)]


def _reunion(id_: int, usuario: dict) -> dict:
    datos = db.obtener(id_)
    if not datos or datos["estado"] == "borrada" or datos["usuario_id"] != usuario["id"]:
        raise HTTPException(404, "No existe esa reunión")
    return datos


def _es_suya(id_: int, usuario: dict) -> str:
    """Chequea que la reunión exista y sea del usuario sin leer la transcripción. Devuelve el estado."""
    d = db.dueno(id_)
    if not d or d[1] == "borrada" or d[0] != usuario["id"]:
        raise HTTPException(404, "No existe esa reunión")
    return d[1]


class Credenciales(BaseModel):
    usuario: str
    contrasena: str


# Freno a quien prueba contraseñas: después de MAX_INTENTOS fallidos seguidos para un usuario, el server no
# vuelve a probar (ni gasta procesador calculando) hasta que pase la espera. Entrar bien borra la cuenta.
MAX_INTENTOS = 8
ESPERA_INTENTOS = 60.0
_intentos: dict[str, tuple[int, float]] = {}  # usuario -> (fallos seguidos, cuándo fue el último)
_intentos_lock = threading.Lock()


def _bloqueado(nombre: str) -> float:
    """Segundos que faltan para poder volver a intentar (0 = puede)."""
    with _intentos_lock:
        fallos, ultimo = _intentos.get(nombre, (0, 0.0))
        falta = ultimo + ESPERA_INTENTOS - time.monotonic()
        if falta <= 0:
            _intentos.pop(nombre, None)
            return 0
        return falta if fallos >= MAX_INTENTOS else 0


def _anotar_fallo(nombre: str) -> None:
    with _intentos_lock:
        if len(_intentos) > 10_000:  # que tampoco se pueda llenar la memoria inventando usuarios
            _intentos.clear()
        _intentos[nombre] = (_intentos.get(nombre, (0, 0.0))[0] + 1, time.monotonic())


@app.post("/api/login")
def login(c: Credenciales):
    nombre = c.usuario.strip().lower()[:64]
    if falta := _bloqueado(nombre):
        raise HTTPException(429, f"Demasiados intentos. Probá de nuevo en {int(falta) + 1} segundos.",
                            headers={"Retry-After": str(int(falta) + 1)})
    resultado = db.iniciar_sesion(c.usuario.strip(), c.contrasena) if len(c.contrasena) <= 1024 else None
    if not resultado:
        _anotar_fallo(nombre)
        time.sleep(0.5)  # frena a quien pruebe contraseñas al azar
        raise HTTPException(401, "Usuario o contraseña incorrectos")
    with _intentos_lock:
        _intentos.pop(nombre, None)
    token, u = resultado
    return {"token": token, "usuario": u["usuario"], "nombre": u["nombre"], "es_admin": bool(u["es_admin"]),
            "cambiar_contrasena": bool(u["cambiar_clave"])}


@app.post("/api/logout")
def logout(usuario: Usuario, authorization: str = Header(default="")):
    db.cerrar_sesion(_token(authorization))
    return {"ok": True}


class CambioContrasena(BaseModel):
    actual: str
    nueva: str


@app.post("/api/contrasena")
def cambiar_contrasena(c: CambioContrasena, usuario: Usuario):
    if not db.iniciar_sesion(usuario["usuario"], c.actual):
        raise HTTPException(400, "La contraseña actual no es correcta")
    if len(c.nueva) < 8:
        raise HTTPException(400, "La contraseña nueva tiene que tener al menos 8 caracteres")
    db.cambiar_contrasena(usuario["id"], c.nueva)
    return {"ok": True}


@app.get("/api/yo")
def yo(usuario: Usuario):
    return {**usuario, "es_admin": bool(usuario["es_admin"]), "plaud_conectado": plaud.conectado(usuario["usuario"]),
            "cambiar_contrasena": bool(usuario["cambiar_clave"])}


# ---- Plaud de cada usuario, conectado desde la app ------------------------------------------
# La cuenta de Plaud queda atada al usuario con el que se inició sesión en la app (el del token).

@app.post("/api/plaud/conectar")
def plaud_conectar(usuario: Usuario):
    try:
        return {"url": plaud_conexion.empezar(usuario["usuario"])}
    except (plaud_conexion.ConexionError, plaud.PlaudError) as e:
        raise HTTPException(409, str(e)) from e


class RespuestaPlaud(BaseModel):
    url: str


@app.post("/api/plaud/terminar")
def plaud_terminar(r: RespuestaPlaud, usuario: Usuario):
    try:
        plaud_conexion.terminar(usuario["usuario"], r.url)
    except plaud_conexion.ConexionError as e:
        raise HTTPException(409, str(e)) from e
    procesar.avisar_trabajo_nuevo()  # que baje sus grabaciones ya
    return {"ok": True, "plaud_conectado": plaud.conectado(usuario["usuario"])}


@app.delete("/api/plaud")
def plaud_desconectar(usuario: Usuario):
    plaud_conexion.desconectar(usuario["usuario"])
    return {"ok": True, "plaud_conectado": False}


# ---- Usuarios del equipo (solo el administrador) --------------------------------------------

_NOMBRE_USUARIO = re.compile(r"^[a-z0-9][a-z0-9._-]{1,29}$")


def _usuario_publico(u: dict) -> dict:
    return {"id": u["id"], "usuario": u["usuario"], "nombre": u["nombre"], "es_admin": bool(u["es_admin"]),
            "cambiar_contrasena": bool(u.get("cambiar_clave")), "plaud_conectado": plaud.conectado(u["usuario"])}


@app.get("/api/usuarios")
def ver_usuarios(admin: Admin):
    return [_usuario_publico(u) for u in db.usuarios()]


class UsuarioNuevo(BaseModel):
    usuario: str
    nombre: str = ""
    contrasena: str
    es_admin: bool = False


@app.post("/api/usuarios", status_code=201)
def crear_usuario(n: UsuarioNuevo, admin: Admin):
    nombre_usuario = n.usuario.strip().lower()
    if not _NOMBRE_USUARIO.match(nombre_usuario):
        raise HTTPException(400, "El usuario va en minúscula, sin espacios ni tildes (por ejemplo: jessi)")
    if db.usuario_por_nombre(nombre_usuario):
        raise HTTPException(400, f"Ya existe el usuario '{nombre_usuario}'")
    if len(n.contrasena) < 8:
        raise HTTPException(400, "La contraseña tiene que tener al menos 8 caracteres")
    try:
        uid = db.crear_usuario(nombre_usuario, n.nombre.strip() or nombre_usuario, n.contrasena, es_admin=n.es_admin,
                               cambiar_clave=True)
    except sqlite3.IntegrityError:  # dos altas del mismo usuario a la vez: la segunda llega cuando ya existe
        raise HTTPException(400, f"Ya existe el usuario '{nombre_usuario}'") from None
    log.info("%s creó el usuario %s desde la app", admin["usuario"], nombre_usuario)
    return _usuario_publico(next(u for u in db.usuarios() if u["id"] == uid))


class ContrasenaTemporal(BaseModel):
    contrasena: str


@app.post("/api/usuarios/{id_}/contrasena")
def poner_contrasena_temporal(id_: int, c: ContrasenaTemporal, admin: Admin):
    """Para quien se olvidó la contraseña: el administrador pone una temporal y la persona la cambia al entrar."""
    if not any(u["id"] == id_ for u in db.usuarios()):
        raise HTTPException(404, "No existe ese usuario")
    if len(c.contrasena) < 8:
        raise HTTPException(400, "La contraseña tiene que tener al menos 8 caracteres")
    db.cambiar_contrasena(id_, c.contrasena, temporal=True)
    return {"ok": True}


@app.get("/api/estado")
def ver_estado(usuario: Usuario):
    return {**procesar.estado, "pendientes": db.contar_pendientes(usuario["id"]), "modelo_whisper": config.MODELO_WHISPER,
            "plaud_activo": config.PLAUD_ACTIVO, "plaud_conectado": plaud.conectado(usuario["usuario"]),
            "resumen_activo": config.RESUMEN_ACTIVO}


@app.get("/api/ocupado")
def ocupado():
    """Lo consulta el vigilante (sin sesión) para no reiniciar el server en medio de una transcripción."""
    return {"ocupado": procesar.estado["trabajando_en"] is not None}


def _ultima_version_app() -> dict:
    """Versión de la app de iPhone que está en el código del server (la última que se subió a TestFlight)."""
    try:
        texto = (config.RAIZ / "ios" / "project.yml").read_text(encoding="utf-8")
    except OSError:
        return {}
    version = re.search(r'MARKETING_VERSION:\s*"?([\d.]+)', texto)
    build = re.search(r'CURRENT_PROJECT_VERSION:\s*"?(\d+)', texto)
    return {"app_version": version.group(1) if version else None, "app_build": int(build.group(1)) if build else None}


_commit: dict = {"hasta": 0.0, "valor": (None, None)}


def _commit_actual() -> tuple[str | None, str | None]:
    """Qué versión del código está corriendo. Preguntarle a git tarda, y solo cambia cuando el server se
    actualiza (y ahí se reinicia), así que se pregunta como mucho una vez por minuto."""
    if time.monotonic() > _commit["hasta"]:
        try:
            commit, fecha = vigilante.git("log", "-1", "--format=%h|%cI", timeout=10).split("|")
        except Exception:
            commit, fecha = None, None
        _commit.update(hasta=time.monotonic() + 60, valor=(commit, fecha))
    return _commit["valor"]


@app.get("/api/version")
def ver_version(usuario: Usuario):
    try:
        estado = json.loads(vigilante.ESTADO.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        estado = {}
    commit, fecha = _commit_actual()
    return {"commit": commit, "fecha": fecha, "ultima_revision": estado.get("ultima_revision"),
            "actualizado_en": estado.get("actualizado_en"), "ultimo_error": estado.get("ultimo_error"),
            "actualiza_solo": os.environ.get("TRANSCRIBIR_VIGILADO") == "1" and vigilante.ACTUALIZAR_SOLO,
            "minutos_actualizar": vigilante.MINUTOS_ACTUALIZAR, **_ultima_version_app()}


@app.post("/api/actualizar")
def actualizar_ahora(usuario: Usuario):
    """Pide al vigilante que busque cambios en GitHub ya, sin esperar los 5 minutos."""
    vigilante.PEDIDO.touch()
    return {"ok": True}


@app.get("/api/reuniones")
def listar(usuario: Usuario, pedido: Request, buscar: str | None = None, cliente: int | None = None):
    return rapido(db.listar_json(usuario["id"], (buscar or "")[:200], cliente_id=cliente).encode("utf-8", "replace"), pedido)


# Columnas que se guardan como JSON y viajan tal cual a la app, con el valor que va si están vacías o rotas
_JSON_DE_REUNION = {"segmentos": "[]", "hablantes": "{}", "mapa": "null", "marcas": "[]", "capitulos": "[]",
                    "datos": "{}", "etiquetas": "[]"}
_CIERRE = {"[": "]", "{": "}"}


def _json_sano(texto: str | None, vacio: str) -> str:
    """El JSON guardado, si tiene pinta de estar entero; si no, el valor vacío (o lo que se pueda rescatar)."""
    if not texto:
        return vacio
    if texto == "null" or (_CIERRE.get(texto[0]) == texto[-1] and vacio[0] in (texto[0], "n")):
        return texto
    return vacio


@app.get("/api/reuniones/{id_}")
def obtener(id_: int, usuario: Usuario, pedido: Request):
    """Abrir una reunión. La transcripción ya está guardada como JSON: se manda tal cual, sin desarmarla y
    volverla a armar en cada pedido (eso era lo más lento de abrir una reunión larga)."""
    d = db.cruda(id_)
    if not d or d["estado"] == "borrada" or d["usuario_id"] != usuario["id"]:
        raise HTTPException(404, "No existe esa reunión")
    crudos = {clave: _json_sano(d.pop(clave, None), vacio) for clave, vacio in _JSON_DE_REUNION.items()}
    if '"texto"' not in crudos["segmentos"]:
        crudos["segmentos"] = "[]"
    voces = d.pop("voces", None)
    d["tiene_audio"] = bool(d.pop("archivo_audio", None))
    try:  # qué voces tienen huella (sin los números)
        d["voces_reconocibles"] = sorted(json.loads(voces)) if voces else []
    except ValueError:
        d["voces_reconocibles"] = []
    d["puntos"] = db.puntos(id_)
    d["fotos"] = db.fotos(id_)
    d["cliente"] = (db.cliente(d["cliente_id"], usuario["id"]) or {}).get("nombre")
    chico = json.dumps(d, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    cuerpo = chico[:-1] + "".join(f',"{clave}":{valor}' for clave, valor in crudos.items()) + "}"
    try:
        return rapido(cuerpo.encode(), pedido)
    except UnicodeEncodeError:  # texto con medio carácter suelto: se arma por el camino lento, que lo limpia
        return rapido({**d, **{c: json.loads(v) for c, v in crudos.items()}}, pedido)


TODO_INCLUIDO = {"resumen", "mapa", "transcripcion"}


@app.get("/api/reuniones/{id_}/texto", response_class=PlainTextResponse)
def texto(id_: int, usuario: Usuario, pedido: Request):
    cuerpo = exportar.markdown(_reunion(id_, usuario), TODO_INCLUIDO).encode("utf-8", "replace")
    etag = '"' + hashlib.blake2b(cuerpo, digest_size=12).hexdigest() + '"'
    cabeceras = {"ETag": etag, "Cache-Control": "private, no-cache"}
    if etag in pedido.headers.get("if-none-match", ""):
        return Response(status_code=304, headers=cabeceras)
    return Response(cuerpo, media_type="text/plain; charset=utf-8", headers=cabeceras)


@app.get("/api/reuniones/{id_}/srt", response_class=PlainTextResponse)
def srt(id_: int, usuario: Usuario):
    d = _reunion(id_, usuario)
    return como_srt(d["segmentos"], d["hablantes"])


@app.get("/api/reuniones/{id_}/exportar")
def exportar_reunion(id_: int, usuario: Usuario, formato: str = "pdf", incluir: str = "resumen,mapa,transcripcion"):
    """formato: pdf | docx | md | txt. incluir: partes separadas por coma (resumen, mapa, transcripcion)."""
    if formato not in exportar.FORMATOS:
        raise HTTPException(400, "Formato no soportado. Usá pdf, docx, md o txt.")
    partes = {p.strip() for p in incluir.split(",")} & TODO_INCLUIDO or TODO_INCLUIDO
    d = _reunion(id_, usuario)
    tipo, extension = exportar.FORMATOS[formato]
    nombre = exportar.nombre_archivo(d["titulo"], extension)
    return Response(
        exportar.exportar(d, formato, partes), media_type=tipo,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(nombre)}"},
    )


@app.get("/api/plantillas")
def plantillas(usuario: Usuario):
    return [{"id": k, "nombre": v["nombre"], "descripcion": v["descripcion"]} for k, v in resumen.PLANTILLAS.items()]


class PedidoResumen(BaseModel):
    plantilla: str
    instrucciones: str | None = None


@app.post("/api/reuniones/{id_}/resumen")
def rehacer_resumen(id_: int, pedido: PedidoResumen, usuario: Usuario):
    """Vuelve a hacer el resumen (y el mapa mental) con otra plantilla, sin volver a transcribir."""
    d = _reunion(id_, usuario)
    if pedido.plantilla not in resumen.PLANTILLAS:
        raise HTTPException(400, "No existe esa plantilla")
    if pedido.plantilla == "personalizada" and not (pedido.instrucciones or "").strip():
        raise HTTPException(400, "Escribí qué querés que saque el resumen")
    if not d["segmentos"] or d["estado"] in ("pendiente", "descargando", "transcribiendo"):
        raise HTTPException(409, "Esperá a que termine de transcribirse")
    db.actualizar(id_, plantilla=pedido.plantilla, instrucciones=(pedido.instrucciones or "").strip()[:2000] or None,
                  estado="resumiendo", error=None)
    procesar.avisar_trabajo_nuevo()
    return {"ok": True}


class Pregunta(BaseModel):
    pregunta: str


@app.get("/api/reuniones/{id_}/preguntas")
def ver_preguntas(id_: int, usuario: Usuario):
    _es_suya(id_, usuario)
    return db.preguntas(id_)


@app.post("/api/reuniones/{id_}/preguntas", status_code=201)
def preguntar(id_: int, p: Pregunta, usuario: Usuario):
    """Le hace una pregunta a la grabación. La respuesta tarda: la app consulta hasta que esté lista."""
    d = _reunion(id_, usuario)
    if not d["segmentos"]:
        raise HTTPException(409, "Esta reunión todavía no tiene transcripción")
    texto_ = p.pregunta.strip()
    if not texto_:
        raise HTTPException(400, "Escribí una pregunta")
    nuevo = db.crear_pregunta(id_, texto_[:2000])
    procesar.avisar_pregunta()
    return {"id": nuevo}


@app.delete("/api/reuniones/{id_}/preguntas")
def borrar_preguntas(id_: int, usuario: Usuario):
    _es_suya(id_, usuario)
    db.borrar_preguntas(id_)
    return {"ok": True}


@app.get("/api/reuniones/{id_}/audio")
def audio(id_: int, usuario: Usuario):
    _es_suya(id_, usuario)
    ruta = (db.cruda(id_) or {}).get("archivo_audio")
    if not ruta or not Path(ruta).exists():
        raise HTTPException(404, "El audio no está en el server")
    return FileResponse(_para_iphone(Path(ruta), id_), media_type="audio/mp4")


_convirtiendo: dict[int, threading.Lock] = {}
_convirtiendo_lock = threading.Lock()


def _para_iphone(ruta: Path, id_: int) -> Path:
    """El iPhone no reproduce OGG/Opus: se convierte una vez a M4A (AAC) y se guarda en datos/audios.
    (No al lado del original: si el original está en la carpeta del celular, la copia se tomaba como un audio nuevo.)"""
    if ruta.suffix.lower() == ".m4a":
        return ruta
    viejo = ruta.with_name(ruta.name + ".m4a")  # donde lo dejaban las versiones anteriores
    if viejo.exists() and viejo.parent.resolve() == config.AUDIOS.resolve():
        return viejo
    destino = procesar.copia_para_iphone(id_)
    with _convirtiendo_lock:
        candado = _convirtiendo.setdefault(id_, threading.Lock())
    with candado:  # si llegan varios pedidos del mismo audio a la vez, convierte uno solo y los demás esperan
        if not destino.exists():
            temporal = destino.with_name(f"{destino.stem}.{secrets.token_hex(4)}.tmp.m4a")
            try:
                proc = subprocess.run(
                    ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(ruta), "-vn", "-ac", "1", "-c:a", "aac",
                     "-b:a", "64k", str(temporal)], capture_output=True)
                if proc.returncode != 0:
                    raise HTTPException(500, "No se pudo convertir el audio")
                temporal.replace(destino)
            finally:
                temporal.unlink(missing_ok=True)
    return destino


def _guardar_subida(archivo: UploadFile, destino: Path, tope_mb: int) -> None:
    """Guarda un archivo subido sin pasarse del tope. Si se pasa o llega vacío, no deja nada en el disco."""
    tope, total = tope_mb << 20, 0
    try:
        with open(destino, "wb") as f:
            while trozo := archivo.file.read(1 << 20):
                total += len(trozo)
                if total > tope:
                    raise HTTPException(413, f"El archivo pesa más de {tope_mb} MB, que es el máximo")
                f.write(trozo)
        if total == 0:
            raise HTTPException(400, "El archivo llegó vacío")
    except BaseException:
        destino.unlink(missing_ok=True)
        raise


@app.post("/api/reuniones", status_code=201)
def subir(usuario: Usuario, archivo: UploadFile = File(...), titulo: str | None = Form(None),
          marcas: str | None = Form(None), notas: str | None = Form(None), cliente: int | None = Form(None)):
    """Para mandar desde el iPhone una nota de voz o un audio del celular.
    marcas: JSON con los momentos marcados al grabar, [{"seg": 125, "nota": "medida de la cocina"}]."""
    nombre, extension, limpio = _nombre_de_audio(archivo.filename)
    # el pedacito al azar evita que dos audios con el mismo nombre subidos en el mismo segundo se pisen
    destino = config.AUDIOS / (f"subida_{usuario['usuario'].lower()}_{int(time.time())}_{secrets.token_hex(3)}"
                               f"_{limpio}{extension}")
    _guardar_subida(archivo, destino, config.MAX_SUBIDA_MB)
    try:
        lista_marcas = json.loads(marcas) if marcas else None
    except (ValueError, RecursionError):
        lista_marcas = None  # unas marcas mal formadas no tienen que impedir la subida del audio
    return {"id": _crear_subida(usuario, f"subida:{destino.name}", destino, titulo or Path(nombre).stem,
                                lista_marcas, notas, cliente)}


def _nombre_de_audio(archivo: str | None) -> tuple[str, str, str]:
    """(nombre, extensión, nombre sin caracteres raros para guardarlo en el disco)"""
    nombre = Path(archivo or "audio").name
    extension = Path(nombre).suffix.lower()
    if extension not in procesar.EXTENSIONES:
        raise HTTPException(400, f"Formato no soportado: {extension or 'sin extensión'}")
    return nombre, extension, re.sub(r"[^\w.-]", "_", Path(nombre).stem)[:60]


def _crear_subida(usuario: dict, origen_id: str, destino: Path, titulo: str, marcas, notas: str | None,
                  cliente: int | None) -> int:
    id_ = db.crear(usuario["id"], "subida", origen_id, titulo, None, None, str(destino))
    extras = {}
    if marcas:
        extras["marcas"] = _marcas(marcas)
    if notas and notas.strip():
        extras["notas"] = notas.strip()[:5000]
    if cliente is not None and db.cliente(cliente, usuario["id"]):
        extras["cliente_id"] = cliente
    if extras:
        db.actualizar(id_, **extras)
    procesar.avisar_trabajo_nuevo()
    return id_


# --- Subir de a pedazos ---
# Por el túnel de Cloudflare un pedido no puede pasar de 100 MB, y una clase larga pesa más. La app manda el audio
# en pedazos seguidos y al final pide armarlo. Si se corta, pregunta hasta dónde llegó y sigue desde ahí. El id lo
# elige la app (un UUID): repetir el pedido final con el mismo id no crea la reunión dos veces.
DIAS_SUBIDA_A_MEDIAS = 7
_subiendo: set[Path] = set()  # subidas con un pedido en curso, para que dos no escriban el mismo archivo


def _parte(subida: uuid.UUID, usuario: dict) -> Path:
    return config.SUBIDAS / f"{usuario['id']}_{subida}.parte"


def _origen_subida(subida: uuid.UUID, usuario: dict) -> str:
    return f"subida:{usuario['id']}:{subida}"


@contextmanager
def _reservar(parte: Path):
    if parte in _subiendo:
        raise HTTPException(409, "Todavía se está recibiendo el pedazo anterior")
    _subiendo.add(parte)
    try:
        yield
    finally:
        _subiendo.discard(parte)


def _recibido(parte: Path) -> int:
    return parte.stat().st_size if parte.exists() else 0


def _borrar_subidas_viejas() -> None:
    limite = time.time() - DIAS_SUBIDA_A_MEDIAS * 86400
    for parte in config.SUBIDAS.glob("*.parte"):
        try:
            if parte not in _subiendo and parte.stat().st_mtime < limite:
                parte.unlink()
        except OSError:
            pass  # la borró otro pedido, o Windows la tiene abierta: queda para la próxima


@app.get("/api/subidas/{subida}")
def ver_subida(subida: uuid.UUID, usuario: Usuario):
    """Hasta dónde llegó una subida. Con `id` si ya terminó y la reunión está creada."""
    return {"recibido": _recibido(_parte(subida, usuario)), "id": db.id_por_origen(_origen_subida(subida, usuario))}


@app.put("/api/subidas/{subida}")
async def recibir_pedazo(subida: uuid.UUID, desde: int, usuario: Usuario, pedido: Request):
    """Recibe los bytes que siguen a `desde`, que tiene que ser justo donde quedó la subida."""
    parte = _parte(subida, usuario)
    with _reservar(parte):
        total = _recibido(parte)
        if desde != total:
            raise HTTPException(409, f"La subida va por {total}")
        if total == 0:
            _borrar_subidas_viejas()
        with open(parte, "ab") as f:
            async for trozo in pedido.stream():
                total += len(trozo)
                if total > config.MAX_SUBIDA_MB << 20:
                    raise HTTPException(413, f"El archivo pesa más de {config.MAX_SUBIDA_MB} MB, que es el máximo")
                f.write(trozo)
    return {"recibido": total}


class FinDeSubida(BaseModel):
    archivo: str
    bytes: int
    titulo: str | None = None
    marcas: list | None = None
    notas: str | None = None
    cliente: int | None = None


@app.post("/api/subidas/{subida}/terminar", status_code=201)
async def terminar_subida(subida: uuid.UUID, fin: FinDeSubida, usuario: Usuario):
    parte, origen = _parte(subida, usuario), _origen_subida(subida, usuario)
    with _reservar(parte):
        if (hecha := db.id_por_origen(origen)) is not None:
            return {"id": hecha}
        nombre, extension, limpio = _nombre_de_audio(fin.archivo)
        destino = config.AUDIOS / f"subida_{usuario['usuario'].lower()}_{subida}_{limpio}{extension}"
        if not destino.exists():  # existe si el server se cortó justo entre mover el audio y anotar la reunión
            total = _recibido(parte)
            if total == 0:
                raise HTTPException(400, "El archivo llegó vacío")
            if total != fin.bytes:
                raise HTTPException(409, f"La subida va por {total}")
            parte.replace(destino)
        return {"id": _crear_subida(usuario, origen, destino, fin.titulo or Path(nombre).stem, fin.marcas,
                                    fin.notas, fin.cliente)}


def _marcas(lista) -> list[dict]:
    """Ordena y limpia los momentos marcados: [{"seg": 125.0, "nota": "..."}]."""
    limpias = []
    for m in lista if isinstance(lista, list) else []:
        try:
            seg = float(m["seg"])
        except (TypeError, KeyError, ValueError, OverflowError):
            continue  # una marca mal armada se saltea; las demás valen
        if math.isfinite(seg) and seg >= 0:
            limpias.append({"seg": round(seg, 1), "nota": str(m.get("nota") or "").strip()[:300]})
    return sorted(limpias, key=lambda m: m["seg"])[:200]


class Marca(BaseModel):
    seg: float
    nota: str = ""


class Cambios(BaseModel):
    titulo: str | None = None
    marcas: list[Marca] | None = None   # reemplaza la lista de momentos marcados
    notas: str | None = None            # notas escritas a mano
    cliente_id: int | None = None       # 0 = sin cliente
    etiquetas: list[str] | None = None
    hablantes: dict[str, str] | None = None  # {"0": "Kamal", "1": "Hernán"}; un nombre vacío vuelve a "Persona N"


@app.patch("/api/reuniones/{id_}")
def renombrar(id_: int, cambios: Cambios, usuario: Usuario):
    d = _reunion(id_, usuario)
    campos = {}
    if cambios.titulo is not None and cambios.titulo.strip():
        campos["titulo"] = cambios.titulo.strip()[:200]
    if cambios.hablantes is not None:
        nombres = dict(d["hablantes"])
        resumen_, mapa = d["resumen"] or "", d["mapa"]
        for clave, nombre in cambios.hablantes.items():
            if not (clave.isascii() and clave.isdigit() and len(clave) <= 3):
                raise HTTPException(400, "Hablante inválido")
            anterior = nombres.get(clave) or f"Persona {int(clave) + 1}"
            nombre = nombre.replace("\\", "").replace('"', "'").strip()[:60]
            if nombre:
                nombres[clave] = nombre
            else:
                nombres.pop(clave, None)
            nuevo = nombres.get(clave) or f"Persona {int(clave) + 1}"
            if nombre and nuevo != anterior:
                _aprender_voz(usuario["id"], nombre, d["voces"].get(clave))
            # El resumen y el mapa ya escritos también pasan a decir el nombre nuevo
            patron = re.compile(rf"(?<!\w){re.escape(anterior)}(?![\w])")
            resumen_ = patron.sub(lambda _: nuevo, resumen_)
            mapa = _en_el_mapa(mapa, lambda t: patron.sub(lambda _: nuevo, t))
        campos["hablantes"] = nombres
        if d["resumen"]:
            campos["resumen"] = resumen_
        if d["mapa"]:
            campos["mapa"] = mapa
    if cambios.marcas is not None:
        campos["marcas"] = _marcas([m.model_dump() for m in cambios.marcas])
    if cambios.notas is not None:
        campos["notas"] = cambios.notas.strip()[:5000] or None
    if cambios.cliente_id is not None:
        if cambios.cliente_id and not db.cliente(cambios.cliente_id, usuario["id"]):
            raise HTTPException(404, "No existe ese cliente")
        campos["cliente_id"] = cambios.cliente_id or None
    if cambios.etiquetas is not None:
        campos["etiquetas"] = list(dict.fromkeys(e.strip().lower()[:30] for e in cambios.etiquetas if e.strip()))[:10]
    if campos:
        db.actualizar(id_, **campos)
    return {"ok": True}


def _en_el_mapa(nodo, cambiar):
    """Aplica un cambio de texto a cada nodo del mapa mental. Se cambia el texto de los nodos, no el JSON entero:
    así corregir la palabra "texto" o "hijos" (que el mapa usa por dentro) no lo rompe."""
    if not isinstance(nodo, dict):
        return nodo
    return {**nodo, "texto": cambiar(str(nodo.get("texto") or "")),
            "hijos": [_en_el_mapa(h, cambiar) for h in nodo.get("hijos") or [] if isinstance(h, dict)]}


def _aprender_voz(usuario_id: int, nombre: str, vector: list[float] | None) -> None:
    """Al ponerle nombre a una voz, el server guarda su huella para reconocerla en las próximas grabaciones."""
    if not vector or not config.RECORDAR_VOCES:
        return
    anterior = next((v for v in db.voces_conocidas(usuario_id) if v["nombre"] == nombre), None)
    muestras = anterior["muestras"] if anterior else 0
    db.guardar_voz(usuario_id, nombre, hablantes.promediar(anterior and anterior["vector"], muestras, vector), muestras + 1)


@app.get("/api/voces")
def voces_conocidas(usuario: Usuario):
    """Las personas cuya voz el server ya reconoce sola."""
    return db.nombres_de_voces(usuario["id"])


@app.delete("/api/voces/{nombre}")
def olvidar_voz(nombre: str, usuario: Usuario):
    db.olvidar_voz(usuario["id"], nombre)
    return {"ok": True}


class Reproceso(BaseModel):
    personas: int | None = None  # cuántas personas hablan; None = que lo adivine


@app.post("/api/reuniones/{id_}/reprocesar")
def reprocesar(id_: int, usuario: Usuario, cuerpo: Reproceso | None = None):
    _es_suya(id_, usuario)
    d = db.cruda(id_)
    # De Plaud se puede volver a bajar; lo demás necesita que el audio siga en el server
    if d["origen"] != "plaud" and not (d["archivo_audio"] and Path(d["archivo_audio"]).exists()):
        raise HTTPException(409, "El audio de esta reunión ya no está en el server: no se puede volver a transcribir")
    personas = cuerpo.personas if cuerpo and cuerpo.personas and 1 <= cuerpo.personas <= 20 else None
    db.actualizar(id_, estado="pendiente", error=None, personas=personas)
    procesar.avisar_trabajo_nuevo()
    return {"ok": True}


@app.delete("/api/reuniones/{id_}")
def borrar(id_: int, usuario: Usuario):
    _es_suya(id_, usuario)
    d = db.cruda(id_)
    # Se borra el audio que guardó el server (subidas, Plaud y la copia para el iPhone). Lo que vos dejaste
    # en tu carpeta del celular no se toca.
    procesar.borrar_audio(id_, d["archivo_audio"])
    for archivo in db.archivos_de_fotos(id_):
        (config.FOTOS / archivo).unlink(missing_ok=True)
    db.borrar(id_)
    return {"ok": True}


@app.post("/api/revisar")
def revisar_ahora(usuario: Usuario):
    procesar.avisar_trabajo_nuevo()
    return {"ok": True}


# ---- Puntos clave: tareas, decisiones, preguntas abiertas y fechas ----------------------------

@app.post("/api/reuniones/{id_}/puntos")
def sacar_puntos(id_: int, usuario: Usuario):
    """Pide (volver a) sacar los puntos clave. Lo escrito a mano y lo ya tildado se conserva."""
    d = _reunion(id_, usuario)
    if not d["segmentos"] or d["estado"] in ("pendiente", "descargando", "transcribiendo"):
        raise HTTPException(409, "Esperá a que termine de transcribirse")
    db.actualizar(id_, puntos_estado="pendiente")
    procesar.avisar_trabajo_nuevo()
    return {"ok": True}


class PuntoNuevo(BaseModel):
    tipo: str = "tarea"
    texto: str
    quien: str | None = None
    fecha: str | None = None   # AAAA-MM-DD
    inicio: float | None = None


def _fecha_valida(fecha: str | None) -> str | None:
    if not fecha:
        return None
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", fecha):
            raise ValueError
        date.fromisoformat(fecha)  # que además exista (no 30 de febrero)
    except ValueError:
        raise HTTPException(400, "La fecha tiene que ser AAAA-MM-DD y existir") from None
    return fecha


@app.post("/api/reuniones/{id_}/puntos/nuevo", status_code=201)
def agregar_punto(id_: int, p: PuntoNuevo, usuario: Usuario):
    _es_suya(id_, usuario)
    if p.tipo not in db.TIPOS_PUNTO or not p.texto.strip():
        raise HTTPException(400, "Falta el texto o el tipo no existe")
    nuevo = db.crear_punto(id_, usuario["id"], p.tipo, p.texto.strip()[:300], (p.quien or "").strip()[:60] or None,
                           fecha=_fecha_valida(p.fecha), inicio=_finito(p.inicio), manual=True)
    return {"id": nuevo}


class CambiosPunto(BaseModel):
    hecho: bool | None = None
    texto: str | None = None
    quien: str | None = None
    fecha: str | None = None   # "" para quitarla


@app.patch("/api/puntos/{id_}")
def cambiar_punto(id_: int, c: CambiosPunto, usuario: Usuario):
    if not db.punto(id_, usuario["id"]):
        raise HTTPException(404, "No existe ese punto")
    campos: dict = {}
    if c.hecho is not None:
        campos["hecho"] = int(c.hecho)
    if c.texto is not None and c.texto.strip():
        campos["texto"] = c.texto.strip()[:300]
    if c.quien is not None:
        campos["quien"] = c.quien.strip()[:60] or None
    if c.fecha is not None:
        campos["fecha"] = _fecha_valida(c.fecha)
    if campos:
        db.actualizar_punto(id_, **campos)
    return {"ok": True}


@app.delete("/api/puntos/{id_}")
def borrar_punto(id_: int, usuario: Usuario):
    if not db.punto(id_, usuario["id"]):
        raise HTTPException(404, "No existe ese punto")
    db.borrar_punto(id_)
    return {"ok": True}


@app.get("/api/pendientes")
def pendientes(usuario: Usuario, todas: bool = False, cliente: int | None = None):
    """Tareas de todas las reuniones juntas; con todas=true incluye las ya hechas."""
    return rapido(db.puntos_de_usuario_json(usuario["id"], ("tarea",), solo_abiertos=not todas,
                                            cliente_id=cliente).encode("utf-8", "replace"))


@app.post("/api/reuniones/{id_}/seguimiento", status_code=201)
def mensaje_de_seguimiento(id_: int, usuario: Usuario, idioma: str = "en"):
    """Pide un borrador de mensaje para mandarle al cliente. Llega como una respuesta más en "Preguntar"."""
    d = _reunion(id_, usuario)
    if not d["segmentos"]:
        raise HTTPException(409, "Esta reunión todavía no tiene transcripción")
    en = "inglés" if idioma == "en" else "español"
    pedido = (f"Escribí un mensaje de seguimiento para mandarle al cliente, EN {en.upper()}, listo para copiar en WhatsApp "
              "o correo: saludo corto, agradecé la visita, repasá lo acordado (con medidas, materiales y montos tal como "
              "se dijeron) y los próximos pasos con quién hace qué y para cuándo. Tono cordial y profesional, sin inventar "
              f"nada. Devolvé solo el mensaje, todo en {en}, sin horas entre corchetes.")
    nuevo = db.crear_pregunta(id_, pedido)
    procesar.avisar_pregunta()
    return {"id": nuevo}


# ---- Corregir palabras y vocabulario propio ---------------------------------------------------

class Correccion(BaseModel):
    buscar: str
    por: str
    recordar: bool = False  # guardarla para que se aplique sola en las próximas grabaciones


@app.post("/api/reuniones/{id_}/corregir")
def corregir(id_: int, c: Correccion, usuario: Usuario):
    """Buscar y reemplazar en toda la reunión (transcripción, resumen, mapa y puntos)."""
    d = _reunion(id_, usuario)
    # sin comillas ni barras: el mapa mental se guarda como JSON y no se tiene que romper
    regla = vocabulario.limpiar_reemplazos([{"de": c.buscar, "a": c.por.replace("\\", "").replace('"', "'")}])
    if not regla:
        raise HTTPException(400, "Escribí qué palabra corregir y cómo tiene que quedar")
    segmentos, cambios = vocabulario.corregir_segmentos(d["segmentos"], regla)
    campos: dict = {"segmentos": segmentos}
    if d["resumen"]:
        campos["resumen"], n = vocabulario.reemplazar(d["resumen"], regla)
        cambios += n
    if d["mapa"]:
        cuenta = [0]

        def en_nodo(t: str) -> str:
            nuevo_, n_ = vocabulario.reemplazar(t, regla)
            cuenta[0] += n_
            return nuevo_

        campos["mapa"] = _en_el_mapa(d["mapa"], en_nodo)
        cambios += cuenta[0]
    for punto in db.puntos(id_):
        texto, n = vocabulario.reemplazar(punto["texto"], regla)
        if n:
            db.actualizar_punto(punto["id"], texto=texto)
            cambios += n
    if cambios:
        db.actualizar(id_, **campos)
    if c.recordar:
        vocab = db.vocabulario(usuario["id"])
        otras = [r for r in vocab["reemplazos"] if r["de"].lower() != regla[0]["de"].lower()]
        db.guardar_vocabulario(usuario["id"], vocab["palabras"], otras + regla)
    return {"cambios": cambios}


class Vocabulario(BaseModel):
    palabras: str = ""
    reemplazos: list[dict] = []


@app.get("/api/vocabulario")
def ver_vocabulario(usuario: Usuario):
    return db.vocabulario(usuario["id"])


@app.put("/api/vocabulario")
def guardar_vocabulario(v: Vocabulario, usuario: Usuario):
    db.guardar_vocabulario(usuario["id"], "\n".join(vocabulario.lista(v.palabras))[:4000],
                           vocabulario.limpiar_reemplazos(v.reemplazos))
    return db.vocabulario(usuario["id"])


# ---- Buscar en todas las grabaciones ----------------------------------------------------------

@app.get("/api/buscar")
def buscar_en_todo(usuario: Usuario, q: str = ""):
    """En qué reuniones y en qué minuto se dijo algo (sin distinguir tildes ni mayúsculas)."""
    return rapido(buscador.buscar(usuario["id"], q.strip()[:200]))


# ---- Clientes ---------------------------------------------------------------------------------

class DatosCliente(BaseModel):
    nombre: str | None = None
    notas: str | None = None
    idioma: str | None = None    # "es", "en" o "" para detectar solo
    palabras: str | None = None  # nombres y términos de este cliente, uno por línea
    instrucciones: str | None = None  # qué tiene que tener en cuenta el resumen con este cliente


def _cliente(id_: int, usuario: dict) -> dict:
    c = db.cliente(id_, usuario["id"])
    if not c:
        raise HTTPException(404, "No existe ese cliente")
    return c


def _campos_cliente(d: DatosCliente) -> dict:
    campos: dict = {}
    if d.nombre is not None and d.nombre.strip():
        campos["nombre"] = d.nombre.strip()[:100]
    if d.notas is not None:
        campos["notas"] = d.notas.strip()[:5000] or None
    if d.idioma is not None:
        if d.idioma not in ("", "es", "en"):
            raise HTTPException(400, "El idioma tiene que ser es, en o vacío")
        campos["idioma"] = d.idioma or None
    if d.instrucciones is not None:
        campos["instrucciones"] = d.instrucciones.strip()[:2000] or None
    if d.palabras is not None:
        campos["palabras"] = "\n".join(vocabulario.lista(d.palabras))[:2000] or None
    return campos


@app.get("/api/clientes")
def ver_clientes(usuario: Usuario):
    return rapido(db.clientes(usuario["id"]))


@app.post("/api/clientes", status_code=201)
def crear_cliente(d: DatosCliente, usuario: Usuario):
    campos = _campos_cliente(d)
    if "nombre" not in campos:
        raise HTTPException(400, "Falta el nombre del cliente")
    nuevo = db.crear_cliente(usuario["id"], campos.pop("nombre"))
    if campos:
        db.actualizar_cliente(nuevo, **campos)
    return {"id": nuevo}


@app.get("/api/clientes/{id_}")
def ficha_cliente(id_: int, usuario: Usuario):
    """Todo lo del cliente junto, para repasar antes de la próxima visita."""
    c = _cliente(id_, usuario)
    uid = usuario["id"]
    return rapido({
        **c,
        "reuniones": db.listar(uid, cliente_id=id_),
        "pendientes": db.puntos_de_usuario(uid, ("tarea",), cliente_id=id_),
        "decisiones": db.puntos_de_usuario(uid, ("decision",), solo_abiertos=False, cliente_id=id_, limite=60),
        "preguntas": db.puntos_de_usuario(uid, ("pregunta",), cliente_id=id_, limite=60),
        "fechas": db.puntos_de_usuario(uid, ("fecha",), cliente_id=id_, limite=60),
    })


@app.patch("/api/clientes/{id_}")
def cambiar_cliente(id_: int, d: DatosCliente, usuario: Usuario):
    _cliente(id_, usuario)
    if campos := _campos_cliente(d):
        db.actualizar_cliente(id_, **campos)
    return {"ok": True}


@app.delete("/api/clientes/{id_}")
def borrar_cliente(id_: int, usuario: Usuario):
    _cliente(id_, usuario)
    db.borrar_cliente(id_)
    return {"ok": True}


# ---- Fotos ------------------------------------------------------------------------------------

EXTENSIONES_FOTO = {".jpg", ".jpeg", ".png", ".heic", ".webp"}
MAX_FOTO_MB = 40


@app.post("/api/reuniones/{id_}/fotos", status_code=201)
def subir_foto(id_: int, usuario: Usuario, archivo: UploadFile = File(...), seg: float | None = Form(None),
               nota: str | None = Form(None)):
    """Una foto de la obra (pizarrón, etiqueta de un material, medida), con el minuto de la grabación en que se sacó."""
    _es_suya(id_, usuario)
    extension = Path(archivo.filename or "foto.jpg").suffix.lower()
    if extension not in EXTENSIONES_FOTO:
        raise HTTPException(400, "Formato de foto no soportado")
    nombre = f"{id_}_{int(time.time() * 1000)}_{secrets.token_hex(3)}{extension}"
    _guardar_subida(archivo, config.FOTOS / nombre, MAX_FOTO_MB)
    seg = _finito(seg)
    nuevo = db.crear_foto(id_, usuario["id"], nombre, seg if seg is not None and seg >= 0 else None,
                          (nota or "").strip()[:300] or None)
    return {"id": nuevo}


@app.get("/api/fotos/{id_}")
def ver_foto(id_: int, usuario: Usuario):
    f = db.foto(id_, usuario["id"])
    if not f or not (config.FOTOS / f["archivo"]).exists():
        raise HTTPException(404, "No existe esa foto")
    # una foto no cambia nunca: la app la guarda y no la vuelve a bajar
    return FileResponse(config.FOTOS / f["archivo"], headers={"Cache-Control": "private, max-age=31536000, immutable"})


@app.delete("/api/fotos/{id_}")
def borrar_foto(id_: int, usuario: Usuario):
    f = db.foto(id_, usuario["id"])
    if not f:
        raise HTTPException(404, "No existe esa foto")
    (config.FOTOS / f["archivo"]).unlink(missing_ok=True)
    db.borrar_foto(id_)
    return {"ok": True}


# ---- Preguntas sobre todas las grabaciones ----------------------------------------------------

@app.get("/api/preguntas")
def ver_preguntas_generales(usuario: Usuario):
    return db.preguntas_generales(usuario["id"])


@app.post("/api/preguntas", status_code=201)
def preguntar_en_todo(p: Pregunta, usuario: Usuario):
    """Pregunta sobre todas tus grabaciones juntas. La respuesta llega sola en unos minutos."""
    texto_ = p.pregunta.strip()
    if not texto_:
        raise HTTPException(400, "Escribí una pregunta")
    nuevo = db.crear_pregunta_general(usuario["id"], texto_[:2000])
    procesar.avisar_pregunta()
    return {"id": nuevo}


@app.delete("/api/preguntas")
def borrar_preguntas_generales(usuario: Usuario):
    db.borrar_preguntas_generales(usuario["id"])
    return {"ok": True}


# ---- Audios: borrar el audio y quedarse con el texto, o unir varias grabaciones ---------------

@app.delete("/api/reuniones/{id_}/audio")
def borrar_solo_audio(id_: int, usuario: Usuario):
    d = _reunion(id_, usuario)
    if d["estado"] != "listo":
        raise HTTPException(409, "Esperá a que termine de procesarse")
    if not procesar.borrar_audio(id_, d["archivo_audio"]):
        raise HTTPException(409, "Este audio no está guardado por el server (o ya se borró)")
    return {"ok": True}


class Union(BaseModel):
    ids: list[int]
    titulo: str | None = None


@app.post("/api/reuniones/unir", status_code=201)
def unir(u: Union, usuario: Usuario):
    """Une varias grabaciones (por ejemplo una visita que quedó partida en dos) en una nueva, en el orden dado.
    Las originales no se tocan."""
    if len(u.ids) < 2 or len(u.ids) > 10 or len(set(u.ids)) != len(u.ids):
        raise HTTPException(400, "Elegí entre 2 y 10 grabaciones distintas")
    partes = [_reunion(i, usuario) for i in u.ids]
    audios = [Path(d["archivo_audio"]) for d in partes if d["archivo_audio"]]
    if len(audios) != len(partes) or not all(a.exists() for a in audios):
        raise HTTPException(409, "Alguna de esas grabaciones no tiene el audio en el server")
    destino = config.AUDIOS / f"union_{usuario['usuario'].lower()}_{int(time.time())}.m4a"
    entradas = [arg for a in audios for arg in ("-i", str(a))]
    filtro = "".join(f"[{i}:a]" for i in range(len(audios))) + f"concat=n={len(audios)}:v=0:a=1"
    proc = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *entradas, "-filter_complex", filtro,
                           "-ac", "1", "-ar", "16000", "-c:a", "aac", "-b:a", "64k", str(destino)], capture_output=True)
    if proc.returncode != 0:
        destino.unlink(missing_ok=True)
        raise HTTPException(500, "No se pudieron unir los audios")
    titulo = (u.titulo or "").strip()[:200] or f"{partes[0]['titulo']} (unida)"
    nuevo = db.crear(usuario["id"], "subida", f"subida:{destino.name}", titulo, partes[0]["grabada_en"], None, str(destino))
    # las marcas se corren según dónde empieza cada parte; las notas se juntan
    marcas, desde = [], 0.0
    for d in partes:
        marcas += [{"seg": m["seg"] + desde, "nota": m["nota"]} for m in d["marcas"]]
        desde += d["duracion_seg"] or (d["segmentos"][-1]["fin"] if d["segmentos"] else 0)
    notas = "\n\n".join(d["notas"] for d in partes if d["notas"])
    db.actualizar(nuevo, marcas=_marcas(marcas), notas=notas or None, cliente_id=partes[0]["cliente_id"])
    procesar.avisar_trabajo_nuevo()
    return {"id": nuevo}


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.StreamHandler(), logging.FileHandler(config.DATOS / "servidor.log", encoding="utf-8")],
    )
    if not db.usuarios():
        log.error("Todavía no hay usuarios. Creá el tuyo con: python -m servidor.usuarios crear <usuario>")
        sys.exit(1)
    plaud.reusar_login_del_server(db.usuarios())
    log.info("Server listo en http://%s:%s (Whisper %s)", config.HOST, config.PUERTO, config.MODELO_WHISPER)
    for u in db.usuarios():
        log.info("Usuario %s: %s", u["usuario"], "Plaud conectado" if plaud.conectado(u["usuario"])
                 else "SIN Plaud (se conecta desde la app: Cuenta > Plaud)")
    threading.Thread(target=procesar.ciclo, daemon=True, name="ciclo").start()
    threading.Thread(target=procesar.ciclo_preguntas, daemon=True, name="preguntas").start()
    uvicorn.run(app, host=config.HOST, port=config.PUERTO, log_level="warning")


if __name__ == "__main__":
    main()
