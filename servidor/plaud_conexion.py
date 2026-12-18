"""Conectar la cuenta de Plaud de un usuario desde la app del iPhone, sin tocar el server.

Cómo funciona:
1. La app pide conectar (con la sesión del usuario que está usando la app: así el server sabe de quién es).
2. El server corre `plaud login` en una carpeta temporal, sin abrir navegador, y le pasa a la app la página
   de inicio de sesión de Plaud.
3. La persona entra a SU cuenta de Plaud en el iPhone. Al terminar, Plaud manda al navegador a
   http://localhost:8199/auth/callback?code=...; la app intercepta esa dirección y se la manda al server.
4. El server se la entrega al `plaud login` que está esperando, y si queda bien, la sesión nueva reemplaza a la
   anterior en datos/plaud/<usuario>.
"""
import logging
import os
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx

from . import config, plaud

log = logging.getLogger("plaud")

PUERTO = 8199  # el CLI de Plaud siempre espera la respuesta en localhost:8199
VENCE_SEG = 240  # el CLI corta a los 2 minutos (+2 de gracia)
PRECARGA = Path(__file__).with_name("plaud_sin_navegador.mjs")


class ConexionError(RuntimeError):
    pass


@dataclass
class _Intento:
    usuario: str
    proceso: subprocess.Popen
    carpeta: Path
    estado: str
    empezado: float = field(default_factory=time.monotonic)
    salida: list[str] = field(default_factory=list)


_cerrojo = threading.Lock()
_intento: _Intento | None = None


def _temporal(usuario: str) -> Path:
    return config.DATOS / "plaud" / f"_conectando_{usuario.lower()}"


def _terminar(intento: _Intento) -> None:
    if intento.proceso.poll() is None:
        if os.name == "nt":  # plaud.cmd abre node aparte: hay que cerrar el árbol entero para liberar el puerto
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(intento.proceso.pid)], capture_output=True)
        intento.proceso.kill()
        try:
            intento.proceso.wait(10)
        except subprocess.TimeoutExpired:
            pass
    shutil.rmtree(intento.carpeta, ignore_errors=True)


def _leer(intento: _Intento, url_lista: threading.Event, url: list[str]) -> None:
    for linea in intento.proceso.stdout:
        linea = linea.rstrip()
        intento.salida.append(linea)
        if linea.startswith("PLAUD_URL ") and not url:
            url.append(linea.removeprefix("PLAUD_URL ").strip())
            url_lista.set()
    url_lista.set()  # el proceso terminó sin dar la dirección


def empezar(usuario: str) -> str:
    """Arranca el inicio de sesión de Plaud para este usuario y devuelve la página donde tiene que entrar."""
    global _intento
    with _cerrojo:
        if _intento and _intento.proceso.poll() is None:
            vencido = time.monotonic() - _intento.empezado > VENCE_SEG
            if _intento.usuario != usuario and not vencido:
                raise ConexionError("Otra persona del equipo está conectando su Plaud justo ahora. Probá en 2 minutos.")
        if _intento:
            _terminar(_intento)
            _intento = None

        carpeta = _temporal(usuario)
        shutil.rmtree(carpeta, ignore_errors=True)
        carpeta.mkdir(parents=True)
        entorno = {**os.environ, "HOME": str(carpeta), "USERPROFILE": str(carpeta), "NO_COLOR": "1",
                   "FORCE_COLOR": "0",
                   "NODE_OPTIONS": f"{os.environ.get('NODE_OPTIONS', '')} --import={PRECARGA.as_uri()}".strip()}
        proceso = subprocess.Popen(
            [plaud._ejecutable(), "login"], env=entorno, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
        )
        intento = _Intento(usuario=usuario, proceso=proceso, carpeta=carpeta, estado="")
        url_lista, url = threading.Event(), []
        threading.Thread(target=_leer, args=(intento, url_lista, url), daemon=True).start()
        if not url_lista.wait(45) or not url:
            _terminar(intento)
            detalle = " ".join(intento.salida)[-400:]
            if "PORT_IN_USE" in detalle or "8199" in detalle:
                raise ConexionError("El server tiene ocupado el puerto de Plaud (8199). Reiniciá el server y probá de nuevo.")
            raise ConexionError(f"Plaud no respondió. {detalle}".strip())
        intento.estado = (parse_qs(urlsplit(url[0]).query).get("state") or [""])[0]
        _intento = intento
        log.info("Conectando Plaud de %s desde la app", usuario)
        return url[0]


def terminar(usuario: str, direccion: str) -> None:
    """Recibe la dirección http://localhost:8199/auth/callback?... que interceptó la app y termina el inicio de sesión."""
    global _intento
    with _cerrojo:
        intento = _intento
        if not intento or intento.usuario != usuario or intento.proceso.poll() is not None:
            raise ConexionError("Ese intento ya venció. Tocá Conectar de nuevo.")
        partes = urlsplit(direccion.strip())
        consulta = parse_qs(partes.query)
        if partes.path != "/auth/callback" or (consulta.get("state") or [""])[0] != intento.estado:
            raise ConexionError("Esa dirección no es la de este inicio de sesión de Plaud.")
        try:
            r = httpx.get(f"http://127.0.0.1:{PUERTO}/auth/callback?{partes.query}", timeout=90)
        except httpx.HTTPError as e:
            _terminar(intento)
            _intento = None
            raise ConexionError(f"No pude terminar el inicio de sesión: {e}") from e
        try:
            codigo = intento.proceso.wait(30)
        except subprocess.TimeoutExpired:
            codigo = None
        nueva = intento.carpeta / ".plaud"
        ok = r.status_code == 200 and codigo == 0 and any(nueva.glob("tokens*.json"))
        if not ok:
            detalle = " ".join(intento.salida)[-300:]
            _terminar(intento)
            _intento = None
            if "error" in consulta:
                raise ConexionError("Plaud no dio permiso. Probá de nuevo y tocá Permitir.")
            raise ConexionError(f"Plaud no quedó conectado. {detalle}".strip())
        _reemplazar_sesion(usuario, nueva)
        _terminar(intento)
        _intento = None
        log.info("Plaud de %s conectado desde la app", usuario)


def _reemplazar_sesion(usuario: str, nueva: Path) -> None:
    destino = plaud.carpeta_usuario(usuario) / ".plaud"
    for intento in range(5):
        try:
            if destino.exists():
                shutil.rmtree(destino)
            shutil.copytree(nueva, destino)
            break
        except OSError:
            if intento == 4:
                raise
            time.sleep(1)  # en Windows, otro proceso de Plaud puede tener un archivo abierto un instante
    plaud._modo.pop(usuario, None)


def desconectar(usuario: str) -> None:
    destino = plaud.carpeta_usuario(usuario) / ".plaud"
    shutil.rmtree(destino, ignore_errors=True)
    plaud._modo.pop(usuario, None)
    log.info("Plaud de %s desconectado desde la app", usuario)
