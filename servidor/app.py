"""API para la app de iPhone + arranque del ciclo de trabajo.

Iniciar:  python -m servidor.app
"""
import logging
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Annotated

import uvicorn
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel

from . import config, db, plaud, procesar
from .transcribir import como_srt, como_texto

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
    return {"token": token, "usuario": u["usuario"], "nombre": u["nombre"], "es_admin": bool(u["es_admin"])}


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
    return {**usuario, "es_admin": bool(usuario["es_admin"]), "plaud_conectado": plaud.conectado(usuario["usuario"])}


@app.get("/api/estado")
def ver_estado(usuario: Usuario):
    return {**procesar.estado, "pendientes": len(db.pendientes(usuario["id"])), "modelo_whisper": config.MODELO_WHISPER,
            "plaud_activo": config.PLAUD_ACTIVO, "plaud_conectado": plaud.conectado(usuario["usuario"]),
            "resumen_activo": config.RESUMEN_ACTIVO}


@app.get("/api/reuniones")
def listar(usuario: Usuario, buscar: str | None = None):
    return db.listar(usuario["id"], buscar)


@app.get("/api/reuniones/{id_}")
def obtener(id_: int, usuario: Usuario):
    datos = _reunion(id_, usuario)
    datos["tiene_audio"] = bool(datos.pop("archivo_audio", None))
    return datos


@app.get("/api/reuniones/{id_}/texto", response_class=PlainTextResponse)
def texto(id_: int, usuario: Usuario):
    d = _reunion(id_, usuario)
    partes = [f"# {d['titulo']}"]
    if d["resumen"]:
        partes.append(d["resumen"])
    partes.append("## Transcripción\n\n" + como_texto(d["segmentos"]))
    return "\n\n".join(partes)


@app.get("/api/reuniones/{id_}/srt", response_class=PlainTextResponse)
def srt(id_: int, usuario: Usuario):
    return como_srt(_reunion(id_, usuario)["segmentos"])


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
def subir(usuario: Usuario, archivo: UploadFile = File(...), titulo: str | None = Form(None)):
    """Para mandar desde el iPhone una nota de voz o un audio del celular."""
    nombre = Path(archivo.filename or "audio").name
    extension = Path(nombre).suffix.lower()
    if extension not in procesar.EXTENSIONES:
        raise HTTPException(400, f"Formato no soportado: {extension or 'sin extensión'}")
    limpio = re.sub(r"[^\w.-]", "_", Path(nombre).stem)[:60]
    destino = config.AUDIOS / f"subida_{usuario['usuario'].lower()}_{int(time.time())}_{limpio}{extension}"
    with open(destino, "wb") as f:
        shutil.copyfileobj(archivo.file, f)
    id_ = db.crear(usuario["id"], "subida", f"subida:{destino.name}", titulo or Path(nombre).stem, None, None, str(destino))
    procesar.avisar_trabajo_nuevo()
    return {"id": id_}


class Cambios(BaseModel):
    titulo: str


@app.patch("/api/reuniones/{id_}")
def renombrar(id_: int, cambios: Cambios, usuario: Usuario):
    _reunion(id_, usuario)
    db.actualizar(id_, titulo=cambios.titulo.strip()[:200])
    return {"ok": True}


@app.post("/api/reuniones/{id_}/reprocesar")
def reprocesar(id_: int, usuario: Usuario):
    _reunion(id_, usuario)
    db.actualizar(id_, estado="pendiente", error=None)
    procesar.avisar_trabajo_nuevo()
    return {"ok": True}


@app.delete("/api/reuniones/{id_}")
def borrar(id_: int, usuario: Usuario):
    d = _reunion(id_, usuario)
    if d["archivo_audio"] and d["origen"] == "subida":
        Path(d["archivo_audio"]).unlink(missing_ok=True)
    db.borrar(id_)
    return {"ok": True}


@app.post("/api/revisar")
def revisar_ahora(usuario: Usuario):
    procesar.avisar_trabajo_nuevo()
    return {"ok": True}


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.StreamHandler(), logging.FileHandler(config.DATOS / "servidor.log", encoding="utf-8")],
    )
    if not db.usuarios():
        sys.exit("Todavía no hay usuarios. Creá el tuyo con:\n  python -m servidor.usuarios crear <usuario>")
    threading.Thread(target=procesar.ciclo, daemon=True, name="ciclo").start()
    uvicorn.run(app, host=config.HOST, port=config.PUERTO, log_level="warning")


if __name__ == "__main__":
    main()
