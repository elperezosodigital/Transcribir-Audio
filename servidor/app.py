"""API para la app de iPhone + arranque del ciclo de trabajo.

Iniciar:  python -m servidor.app
"""
import logging
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import uvicorn
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel

from . import config, db, procesar
from .transcribir import como_srt, como_texto

log = logging.getLogger("app")
app = FastAPI(title="Transcribir Audio", version="1.0")


def autorizar(authorization: str = Header(default="")) -> None:
    clave = authorization.removeprefix("Bearer ").strip()
    if not config.CLAVE_API or not secrets.compare_digest(clave, config.CLAVE_API):
        raise HTTPException(401, "Clave incorrecta")


def _reunion(id_: int) -> dict:
    datos = db.obtener(id_)
    if not datos or datos["estado"] == "borrada":
        raise HTTPException(404, "No existe esa reunión")
    return datos


@app.get("/api/estado", dependencies=[Depends(autorizar)])
def ver_estado():
    return {**procesar.estado, "pendientes": len(db.pendientes()), "modelo_whisper": config.MODELO_WHISPER,
            "plaud_activo": config.PLAUD_ACTIVO, "resumen_activo": config.RESUMEN_ACTIVO}


@app.get("/api/reuniones", dependencies=[Depends(autorizar)])
def listar(buscar: str | None = None):
    return db.listar(buscar)


@app.get("/api/reuniones/{id_}", dependencies=[Depends(autorizar)])
def obtener(id_: int):
    datos = _reunion(id_)
    datos.pop("archivo_audio", None)
    datos["tiene_audio"] = bool(db.obtener(id_)["archivo_audio"])
    return datos


@app.get("/api/reuniones/{id_}/texto", dependencies=[Depends(autorizar)], response_class=PlainTextResponse)
def texto(id_: int):
    d = _reunion(id_)
    partes = [f"# {d['titulo']}"]
    if d["resumen"]:
        partes.append(d["resumen"])
    partes.append("## Transcripción\n\n" + como_texto(d["segmentos"]))
    return "\n\n".join(partes)


@app.get("/api/reuniones/{id_}/srt", dependencies=[Depends(autorizar)], response_class=PlainTextResponse)
def srt(id_: int):
    return como_srt(_reunion(id_)["segmentos"])


@app.get("/api/reuniones/{id_}/audio", dependencies=[Depends(autorizar)])
def audio(id_: int):
    ruta = _reunion(id_)["archivo_audio"]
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


@app.post("/api/reuniones", dependencies=[Depends(autorizar)], status_code=201)
def subir(archivo: UploadFile = File(...), titulo: str | None = Form(None)):
    """Para mandar desde el iPhone una nota de voz o un audio del celular."""
    nombre = Path(archivo.filename or "audio").name
    extension = Path(nombre).suffix.lower()
    if extension not in procesar.EXTENSIONES:
        raise HTTPException(400, f"Formato no soportado: {extension or 'sin extensión'}")
    limpio = re.sub(r"[^\w.-]", "_", Path(nombre).stem)[:60]
    destino = config.AUDIOS / f"subida_{int(time.time())}_{limpio}{extension}"
    with open(destino, "wb") as f:
        shutil.copyfileobj(archivo.file, f)
    id_ = db.crear("subida", f"subida:{destino.name}", titulo or Path(nombre).stem, None, None, str(destino))
    procesar.avisar_trabajo_nuevo()
    return {"id": id_}


class Cambios(BaseModel):
    titulo: str


@app.patch("/api/reuniones/{id_}", dependencies=[Depends(autorizar)])
def renombrar(id_: int, cambios: Cambios):
    _reunion(id_)
    db.actualizar(id_, titulo=cambios.titulo.strip()[:200])
    return {"ok": True}


@app.post("/api/reuniones/{id_}/reprocesar", dependencies=[Depends(autorizar)])
def reprocesar(id_: int):
    _reunion(id_)
    db.actualizar(id_, estado="pendiente", error=None)
    procesar.avisar_trabajo_nuevo()
    return {"ok": True}


@app.delete("/api/reuniones/{id_}", dependencies=[Depends(autorizar)])
def borrar(id_: int):
    d = _reunion(id_)
    if d["archivo_audio"] and d["origen"] == "subida":
        Path(d["archivo_audio"]).unlink(missing_ok=True)
    db.borrar(id_)
    return {"ok": True}


@app.post("/api/revisar", dependencies=[Depends(autorizar)])
def revisar_ahora():
    procesar.avisar_trabajo_nuevo()
    return {"ok": True}


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.StreamHandler(), logging.FileHandler(config.DATOS / "servidor.log", encoding="utf-8")],
    )
    if len(config.CLAVE_API) < 20:
        sys.exit("Falta CLAVE_API en el archivo .env (mínimo 20 caracteres). Generá una con:\n"
                 "  python -c \"import secrets; print(secrets.token_urlsafe(32))\"")
    threading.Thread(target=procesar.ciclo, daemon=True, name="ciclo").start()
    uvicorn.run(app, host=config.HOST, port=config.PUERTO, log_level="warning")


if __name__ == "__main__":
    main()
