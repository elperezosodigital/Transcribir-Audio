"""Baja grabaciones de Plaud usando la herramienta oficial de línea de comandos (npm @plaud-ai/cli).

Solo descarga el audio original: NO usa la transcripción de Plaud, así que no gasta tus minutos.
Cada usuario del equipo tiene su propia sesión de Plaud, guardada en datos/plaud/<usuario>.
Se conecta desde la app (Cuenta > Plaud) o en el server con:  python -m servidor.usuarios plaud <usuario>
"""
import json
import logging
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

from . import config

log = logging.getLogger("plaud")


@dataclass
class Grabacion:
    id: str
    titulo: str
    grabada_en: str | None
    duracion_seg: int | None


class PlaudError(RuntimeError):
    pass


def _ejecutable() -> str:
    for nombre in ("plaud.cmd", "plaud"):  # en Windows npm instala plaud.cmd
        ruta = shutil.which(nombre)
        if ruta:
            return ruta
    raise PlaudError("No encuentro el comando 'plaud'. Instalalo con: npm install -g @plaud-ai/cli")


def carpeta_usuario(usuario: str) -> Path:
    """Carpeta que el CLI de Plaud usa como 'inicio' para este usuario (ahí guarda su sesión)."""
    return config.DATOS / "plaud" / usuario.lower()


def conectado(usuario: str) -> bool:
    return any((carpeta_usuario(usuario) / ".plaud").glob("tokens*.json"))


def reusar_login_del_server(usuarios: list) -> None:
    """Si alguien hizo `plaud login` directo en el server (queda en la carpeta del usuario de Windows) y ningún
    usuario del equipo tiene Plaud conectado, esa sesión pasa al administrador."""
    existente = Path.home() / ".plaud"
    if not usuarios or not any(existente.glob("tokens*.json")) or any(conectado(u["usuario"]) for u in usuarios):
        return
    admin = next((u for u in usuarios if u["es_admin"]), usuarios[0])
    destino = carpeta_usuario(admin["usuario"]) / ".plaud"
    shutil.copytree(existente, destino, dirs_exist_ok=True)
    log.info("Usé el 'plaud login' que ya estaba hecho en el server para %s", admin["usuario"])


def entorno_de(usuario: str) -> dict:
    inicio = str(carpeta_usuario(usuario))
    # El CLI busca su sesión en la carpeta de inicio: HOME en Linux/Mac, USERPROFILE en Windows
    return {**os.environ, "HOME": inicio, "USERPROFILE": inicio, "NO_COLOR": "1", "FORCE_COLOR": "0"}


def _correr(usuario: str, *args: str, timeout: int = 180) -> str:
    entorno = entorno_de(usuario)
    proc = subprocess.run(
        [_ejecutable(), *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout, env=entorno, stdin=subprocess.DEVNULL,
    )
    salida = (proc.stdout or "") + (proc.stderr or "")
    if proc.returncode != 0:
        # Ojo: con una cuenta de Plaud vieja ("Portal"), `recordings` falla con un texto que también dice
        # "run `plaud login`" aunque la sesión esté bien. Eso NO es sesión vencida: se usa el modo portal.
        if _es_sesion_vencida(salida):
            log.warning("Plaud de %s pide volver a iniciar sesión. Respuesta: %s", usuario, salida.strip()[:300])
            raise PlaudError(f"La sesión de Plaud de {usuario} venció. Volvé a conectarla en la app: Cuenta > Plaud.")
        raise PlaudError(f"plaud {' '.join(args)} falló: {salida.strip()[:500]}")
    return proc.stdout


def _es_sesion_vencida(salida: str) -> bool:
    if "legacy portal" in salida.lower() or "not available with the identity link" in salida:
        return False
    return ("AUTH_FAILED" in salida or "Token invalid or expired" in salida or "Not authenticated" in salida
            or "AUTH_REQUIRED" in salida)


def _a_iso(valor) -> str | None:
    if valor in (None, ""):
        return None
    if isinstance(valor, (int, float)):  # epoch en ms o en s
        seg = valor / 1000 if valor > 10_000_000_000 else valor
        return datetime.fromtimestamp(seg, timezone.utc).isoformat(timespec="seconds")
    return str(valor)


def _a_segundos(valor) -> int | None:
    if valor in (None, ""):
        return None
    return int(float(valor) / 1000)  # Plaud da la duración en milisegundos


def _primero(d: dict, *claves):
    for c in claves:
        if d.get(c) not in (None, ""):
            return d[c]
    return None


# ---- Enlace "identity" (el que usa `plaud login` por defecto) -------------------------------

def _listar_v2(usuario: str, desde_ms: int) -> list[Grabacion]:
    grabaciones, cursor = [], None
    for _ in range(20):  # tope de páginas por revisión
        args = ["recordings", "list", "--json", "--limit", "100", "--start-date", str(desde_ms)]
        if cursor:
            args += ["--cursor", cursor]
        datos = json.loads(_correr(usuario, *args))
        for r in datos.get("recordings", []):
            rid = _primero(r, "file_id", "id")
            if not rid:
                continue
            grabaciones.append(Grabacion(
                id=str(rid),
                titulo=str(_primero(r, "name", "title", "filename") or rid),
                grabada_en=_a_iso(_primero(r, "start_at", "start_time", "recorded_at", "created_at")),
                duracion_seg=_a_segundos(_primero(r, "duration", "duration_ms")),
            ))
        cursor = datos.get("next_cursor")
        if not cursor:
            break
    return grabaciones


def _bajar_v2(usuario: str, rec_id: str, destino: Path) -> None:
    _correr(usuario, "recordings", "get", rec_id, "--output", str(destino), timeout=1800)


# ---- Enlace "portal" (sesiones viejas del CLI) ---------------------------------------------

_FILA = re.compile(r"^\s{2}(\S+)\s{2,}(.*?)\s{2,}(\S.*?)\s{2,}(\S+)\s*$")


def _listar_portal(usuario: str, desde: datetime) -> list[Grabacion]:
    salida = _correr(usuario, "files", "--page-size", "100", "--date-from", desde.strftime("%Y-%m-%d"))
    grabaciones, en_tabla = [], False
    for linea in salida.splitlines():
        if "─" in linea:  # la línea separadora de la tabla
            en_tabla = True
            continue
        if not en_tabla or not linea.strip() or linea.strip().startswith("Page "):
            continue
        m = _FILA.match(linea)
        if m:
            grabaciones.append(Grabacion(id=m[1], titulo=m[2].strip(), grabada_en=m[3].strip(), duracion_seg=None))
    return grabaciones


def _bajar_portal(usuario: str, rec_id: str, destino: Path) -> None:
    salida = _correr(usuario, "audio", rec_id)
    url = next((l.strip() for l in salida.splitlines() if l.strip().startswith("https://")), None)
    if not url:
        raise PlaudError(f"Plaud todavía no tiene el audio de {rec_id} listo para bajar.")
    with httpx.stream("GET", url, timeout=600, follow_redirects=True) as r:
        r.raise_for_status()
        with open(destino, "wb") as f:
            for trozo in r.iter_bytes(1 << 20):
                f.write(trozo)


# ---- Interfaz pública ----------------------------------------------------------------------

_modo: dict[str, str] = {}  # por usuario: "v2" o "portal"


def grabaciones_recientes(usuario: str, dias: int = config.PLAUD_DIAS) -> list[Grabacion]:
    desde = datetime.now(timezone.utc) - timedelta(days=dias)
    sesion = carpeta_usuario(usuario) / ".plaud"
    if (sesion / "tokens.json").exists() and not (sesion / "tokens-identity.json").exists():
        _modo[usuario] = "portal"  # cuenta de Plaud vieja: el CLI la guarda como "Portal" y no tiene `recordings`
    if _modo.get(usuario) != "portal":
        try:
            lista = _listar_v2(usuario, int(desde.timestamp() * 1000))
            _modo[usuario] = "v2"
            return lista
        except PlaudError as e:
            if "not available" not in str(e) and "portal" not in str(e).lower():
                raise
            _modo[usuario] = "portal"
    return _listar_portal(usuario, desde)


def bajar(usuario: str, grabacion: Grabacion) -> Path:
    seguro = re.sub(r"[^A-Za-z0-9_-]", "_", grabacion.id)
    destino = config.AUDIOS / f"plaud_{usuario.lower()}_{seguro}.audio"
    if destino.exists() and destino.stat().st_size > 0:
        return destino
    temporal = destino.with_suffix(".parcial")
    temporal.unlink(missing_ok=True)
    for intento in range(3):
        try:
            (_bajar_portal if _modo.get(usuario) == "portal" else _bajar_v2)(usuario, grabacion.id, temporal)
            break
        except PlaudError:
            if intento == 2:
                raise
            time.sleep(30)
    temporal.replace(destino)
    return destino
