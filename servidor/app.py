"""API para la app de iPhone + arranque del ciclo de trabajo.

Iniciar:  python -m servidor.app
"""
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import quote
from typing import Annotated

import uvicorn
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse, Response
from pydantic import BaseModel

from . import (buscar as buscador, config, db, exportar, hablantes, plaud, plaud_conexion, procesar, resumen, vigilante,
               vocabulario)
from .transcribir import como_srt

log = logging.getLogger("app")
app = FastAPI(title="Transcribir Audio", version="1.0")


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


class Credenciales(BaseModel):
    usuario: str
    contrasena: str


@app.post("/api/login")
def login(c: Credenciales):
    resultado = db.iniciar_sesion(c.usuario.strip(), c.contrasena)
    if not resultado:
        time.sleep(1)  # frena a quien pruebe contraseñas al azar
        raise HTTPException(401, "Usuario o contraseña incorrectos")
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
    uid = db.crear_usuario(nombre_usuario, n.nombre.strip() or nombre_usuario, n.contrasena, es_admin=n.es_admin,
                           cambiar_clave=True)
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
    return {**procesar.estado, "pendientes": len(db.pendientes(usuario["id"])), "modelo_whisper": config.MODELO_WHISPER,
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


@app.get("/api/version")
def ver_version(usuario: Usuario):
    try:
        estado = json.loads(vigilante.ESTADO.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        estado = {}
    try:
        commit, fecha = vigilante.git("log", "-1", "--format=%h|%cI", timeout=10).split("|")
    except Exception:
        commit, fecha = None, None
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
def listar(usuario: Usuario, buscar: str | None = None, cliente: int | None = None):
    return db.listar(usuario["id"], buscar, cliente_id=cliente)


@app.get("/api/reuniones/{id_}")
def obtener(id_: int, usuario: Usuario):
    datos = _reunion(id_, usuario)
    datos["tiene_audio"] = bool(datos.pop("archivo_audio", None))
    datos["voces_reconocibles"] = sorted(datos.pop("voces", None) or {})  # qué voces tienen huella (sin los números)
    datos["puntos"] = db.puntos(id_)
    datos["fotos"] = db.fotos(id_)
    datos["cliente"] = (db.cliente(datos["cliente_id"], usuario["id"]) or {}).get("nombre")
    return datos


TODO_INCLUIDO = {"resumen", "mapa", "transcripcion"}


@app.get("/api/reuniones/{id_}/texto", response_class=PlainTextResponse)
def texto(id_: int, usuario: Usuario):
    return exportar.markdown(_reunion(id_, usuario), TODO_INCLUIDO)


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
    _reunion(id_, usuario)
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
    _reunion(id_, usuario)
    db.borrar_preguntas(id_)
    return {"ok": True}


@app.get("/api/reuniones/{id_}/audio")
def audio(id_: int, usuario: Usuario):
    ruta = _reunion(id_, usuario)["archivo_audio"]
    if not ruta or not Path(ruta).exists():
        raise HTTPException(404, "El audio no está en el server")
    return FileResponse(_para_iphone(Path(ruta)), media_type="audio/mp4")


def _para_iphone(ruta: Path) -> Path:
    """El iPhone no reproduce OGG/Opus: se convierte una vez a M4A (AAC) y se guarda al lado."""
    if ruta.suffix.lower() == ".m4a":
        return ruta
    destino = ruta.with_name(ruta.name + ".m4a")
    if not destino.exists():
        temporal = destino.with_name(destino.stem + ".tmp.m4a")
        proc = subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(ruta), "-vn", "-ac", "1", "-c:a", "aac", "-b:a", "64k", str(temporal)],
            capture_output=True,
        )
        if proc.returncode != 0:
            raise HTTPException(500, "No se pudo convertir el audio")
        temporal.replace(destino)
    return destino


@app.post("/api/reuniones", status_code=201)
def subir(usuario: Usuario, archivo: UploadFile = File(...), titulo: str | None = Form(None),
          marcas: str | None = Form(None), notas: str | None = Form(None), cliente: int | None = Form(None)):
    """Para mandar desde el iPhone una nota de voz o un audio del celular.
    marcas: JSON con los momentos marcados al grabar, [{"seg": 125, "nota": "medida de la cocina"}]."""
    nombre = Path(archivo.filename or "audio").name
    extension = Path(nombre).suffix.lower()
    if extension not in procesar.EXTENSIONES:
        raise HTTPException(400, f"Formato no soportado: {extension or 'sin extensión'}")
    limpio = re.sub(r"[^\w.-]", "_", Path(nombre).stem)[:60]
    destino = config.AUDIOS / f"subida_{usuario['usuario'].lower()}_{int(time.time())}_{limpio}{extension}"
    with open(destino, "wb") as f:
        shutil.copyfileobj(archivo.file, f)
    id_ = db.crear(usuario["id"], "subida", f"subida:{destino.name}", titulo or Path(nombre).stem, None, None, str(destino))
    extras = {}
    if marcas:
        try:
            extras["marcas"] = _marcas(json.loads(marcas))
        except (json.JSONDecodeError, TypeError, ValueError):
            pass  # unas marcas mal formadas no tienen que impedir la subida del audio
    if notas and notas.strip():
        extras["notas"] = notas.strip()[:5000]
    if cliente is not None and db.cliente(cliente, usuario["id"]):
        extras["cliente_id"] = cliente
    if extras:
        db.actualizar(id_, **extras)
    procesar.avisar_trabajo_nuevo()
    return {"id": id_}


def _marcas(lista) -> list[dict]:
    """Ordena y limpia los momentos marcados: [{"seg": 125.0, "nota": "..."}]."""
    limpias = []
    for m in lista if isinstance(lista, list) else []:
        seg = float(m["seg"])
        if seg >= 0:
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
        resumen_, mapa = d["resumen"] or "", json.dumps(d["mapa"], ensure_ascii=False) if d["mapa"] else ""
        for clave, nombre in cambios.hablantes.items():
            if not clave.isdigit():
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
            mapa = patron.sub(lambda _: nuevo, mapa)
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
    _reunion(id_, usuario)
    personas = cuerpo.personas if cuerpo and cuerpo.personas and 1 <= cuerpo.personas <= 20 else None
    db.actualizar(id_, estado="pendiente", error=None, personas=personas)
    procesar.avisar_trabajo_nuevo()
    return {"ok": True}


@app.delete("/api/reuniones/{id_}")
def borrar(id_: int, usuario: Usuario):
    d = _reunion(id_, usuario)
    if d["archivo_audio"] and d["origen"] == "subida":
        Path(d["archivo_audio"]).unlink(missing_ok=True)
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
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", fecha):
        raise HTTPException(400, "La fecha tiene que ser AAAA-MM-DD")
    return fecha


@app.post("/api/reuniones/{id_}/puntos/nuevo", status_code=201)
def agregar_punto(id_: int, p: PuntoNuevo, usuario: Usuario):
    _reunion(id_, usuario)
    if p.tipo not in db.TIPOS_PUNTO or not p.texto.strip():
        raise HTTPException(400, "Falta el texto o el tipo no existe")
    nuevo = db.crear_punto(id_, usuario["id"], p.tipo, p.texto.strip()[:300], (p.quien or "").strip()[:60] or None,
                           fecha=_fecha_valida(p.fecha), inicio=p.inicio, manual=True)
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
    return db.puntos_de_usuario(usuario["id"], ("tarea",), solo_abiertos=not todas, cliente_id=cliente)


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
        campos["mapa"], n = vocabulario.reemplazar(json.dumps(d["mapa"], ensure_ascii=False), regla)
        cambios += n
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
    return buscador.buscar(usuario["id"], q.strip()[:200])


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
    return db.clientes(usuario["id"])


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
    return {
        **c,
        "reuniones": db.listar(uid, cliente_id=id_),
        "pendientes": db.puntos_de_usuario(uid, ("tarea",), cliente_id=id_),
        "decisiones": db.puntos_de_usuario(uid, ("decision",), solo_abiertos=False, cliente_id=id_, limite=60),
        "preguntas": db.puntos_de_usuario(uid, ("pregunta",), cliente_id=id_, limite=60),
        "fechas": db.puntos_de_usuario(uid, ("fecha",), cliente_id=id_, limite=60),
    }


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


@app.post("/api/reuniones/{id_}/fotos", status_code=201)
def subir_foto(id_: int, usuario: Usuario, archivo: UploadFile = File(...), seg: float | None = Form(None),
               nota: str | None = Form(None)):
    """Una foto de la obra (pizarrón, etiqueta de un material, medida), con el minuto de la grabación en que se sacó."""
    _reunion(id_, usuario)
    extension = Path(archivo.filename or "foto.jpg").suffix.lower()
    if extension not in EXTENSIONES_FOTO:
        raise HTTPException(400, "Formato de foto no soportado")
    nombre = f"{id_}_{int(time.time() * 1000)}{extension}"
    with open(config.FOTOS / nombre, "wb") as f:
        shutil.copyfileobj(archivo.file, f)
    nuevo = db.crear_foto(id_, usuario["id"], nombre, seg if seg is not None and seg >= 0 else None,
                          (nota or "").strip()[:300] or None)
    return {"id": nuevo}


@app.get("/api/fotos/{id_}")
def ver_foto(id_: int, usuario: Usuario):
    f = db.foto(id_, usuario["id"])
    if not f or not (config.FOTOS / f["archivo"]).exists():
        raise HTTPException(404, "No existe esa foto")
    return FileResponse(config.FOTOS / f["archivo"])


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
