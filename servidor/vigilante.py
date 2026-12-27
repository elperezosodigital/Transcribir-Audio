"""Mantiene el server andando y actualizado solo desde GitHub.

Arranca el server (python -m servidor.app) y cada MINUTOS_ACTUALIZAR minutos se fija si hay cambios nuevos
en GitHub. Si los hay, espera a que el server no esté transcribiendo, baja los cambios (git pull), instala
paquetes nuevos si cambió requirements.txt y reinicia el server. Si el server se cae, lo vuelve a levantar.

Iniciar:  python -m servidor.vigilante   (lo hace iniciar.bat)
Registro: datos/actualizaciones.log
"""
import json
import logging
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

from . import config

log = logging.getLogger("vigilante")

MINUTOS_ACTUALIZAR = float(os.environ.get("MINUTOS_ACTUALIZAR", "5"))
ACTUALIZAR_SOLO = os.environ.get("ACTUALIZAR_SOLO", "si").lower() in ("si", "sí", "1", "true", "yes")
# Si el server lleva más de tantas horas ocupado, se actualiza igual (lo que estaba a medias vuelve a empezar solo).
HORAS_MAXIMAS_ESPERA = float(os.environ.get("HORAS_MAXIMAS_ESPERA", "4"))

PEDIDO = config.DATOS / "actualizar_ahora"  # lo crea el botón "Actualizar server ahora" de la app
ESTADO = config.DATOS / "actualizacion.json"  # lo lee la app para mostrar la versión
PID = config.DATOS / "server.pid"  # para cerrar un server que quedó suelto si el vigilante se cortó de golpe
SALIDA_REINICIAR_VIGILANTE = 3  # iniciar.bat vuelve a arrancar el vigilante con su código nuevo
PUERTO_CANDADO = config.PUERTO + 1  # puerto local que usa el vigilante para que no corran dos a la vez


def _ahora() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _git_exe() -> str:
    for candidato in (shutil.which("git"), r"C:\Program Files\Git\cmd\git.exe"):
        if candidato and Path(candidato).exists():
            return candidato
    return "git"


def git(*args: str, timeout: int = 120) -> str:
    r = subprocess.run([_git_exe(), *args], cwd=config.RAIZ, capture_output=True, text=True, timeout=timeout,
                       encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip() or f"git {' '.join(args)} falló")
    return r.stdout.strip()


def guardar_estado(**cambios) -> None:
    try:
        datos = json.loads(ESTADO.read_text(encoding="utf-8")) if ESTADO.exists() else {}
    except (OSError, ValueError):
        datos = {}
    datos.update(cambios)
    ESTADO.write_text(json.dumps(datos, ensure_ascii=False, indent=1), encoding="utf-8")


def hay_cambios() -> tuple[str, str] | None:
    """Baja la info de GitHub (sin tocar archivos). Devuelve (commit actual, commit nuevo) si hay algo nuevo."""
    git("fetch", "--quiet", timeout=180)
    actual = git("rev-parse", "HEAD")
    nuevo = git("rev-parse", "@{upstream}")
    if actual == nuevo or _es_ancestro(nuevo, actual):  # al día, o con cambios locales más nuevos
        return None
    return actual, nuevo


def _es_ancestro(a: str, b: str) -> bool:
    try:
        git("merge-base", "--is-ancestor", a, b, timeout=30)
        return True
    except RuntimeError:
        return False


def archivos_cambiados(desde: str, hasta: str) -> list[str]:
    return [l for l in git("diff", "--name-only", desde, hasta).splitlines() if l]


def server_ocupado() -> bool:
    """Pregunta al server si está transcribiendo. Si no contesta (arrancando o versión vieja), cuenta como libre."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{config.PUERTO}/api/ocupado", timeout=5) as r:
            return bool(json.load(r).get("ocupado"))
    except Exception:
        return False


def cerrar_server_suelto() -> None:
    """Si quedó corriendo un server de una vez anterior (el vigilante se cerró de golpe), lo cierra para liberar el puerto."""
    try:
        pid = int(PID.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return
    PID.unlink(missing_ok=True)
    if os.name != "nt":
        return
    lista = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True, text=True)
    if "python" in lista.stdout.lower():  # que sea un Python y no otro programa que heredó el número
        log.info("Cerrando un server que había quedado abierto (PID %s)", pid)
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
        time.sleep(2)


class Server:
    def __init__(self) -> None:
        self.proceso: subprocess.Popen | None = None
        self.caidas_seguidas = 0
        self.arranco_en = 0.0

    def arrancar(self) -> None:
        cerrar_server_suelto()
        log.info("Arrancando el server")
        self.proceso = subprocess.Popen([sys.executable, "-m", "servidor.app"], cwd=config.RAIZ,
                                        env={**config.ENTORNO_ORIGINAL, "TRANSCRIBIR_VIGILADO": "1"})
        self.arranco_en = time.time()
        PID.write_text(str(self.proceso.pid), encoding="utf-8")

    def parar(self) -> None:
        if not self.proceso or self.proceso.poll() is not None:
            return
        log.info("Parando el server")
        self.proceso.terminate()
        try:
            self.proceso.wait(30)
        except subprocess.TimeoutExpired:
            self.proceso.kill()
            self.proceso.wait(30)

    def revisar(self) -> None:
        """Si el server se cayó, lo levanta de nuevo (esperando más si se cae seguido)."""
        if self.proceso is None:
            self.arrancar()
            return
        codigo = self.proceso.poll()
        if codigo is None:
            if time.time() - self.arranco_en > 600:
                self.caidas_seguidas = 0
            return
        self.caidas_seguidas += 1
        espera = min(300, 10 * self.caidas_seguidas)
        log.warning("El server se cerró (código %s). Lo vuelvo a arrancar en %s s", codigo, espera)
        time.sleep(espera)
        self.arrancar()


def actualizar(server: Server, actual: str, nuevo: str) -> bool:
    """Baja los cambios y reinicia. Devuelve True si hay que reiniciar también el vigilante."""
    cambiados = archivos_cambiados(actual, nuevo)
    log.info("Actualizando %s -> %s (%s archivos)", actual[:7], nuevo[:7], len(cambiados))
    git("pull", "--ff-only", "--quiet", timeout=300)
    if "requirements.txt" in cambiados:
        log.info("Cambió requirements.txt: instalando paquetes")
        r = subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-r", "requirements.txt"],
                           cwd=config.RAIZ, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode != 0:
            log.error("pip install falló: %s", r.stderr[-2000:])
            guardar_estado(ultimo_error="No se pudieron instalar los paquetes nuevos: " + r.stderr.strip()[-300:])
    server.parar()
    guardar_estado(actualizado_en=_ahora(), commit=nuevo[:7])
    if {"servidor/vigilante.py", "servidor/config.py"} & set(cambiados):
        return True
    server.arrancar()
    return False


def _un_solo_vigilante() -> socket.socket:
    """Ocupa un puerto local como candado: si ya hay un vigilante andando (por la tarea programada y alguien hizo
    doble clic en iniciar.bat), este espera callado y solo toma el control si el otro se cierra."""
    avisado = False
    while True:
        candado = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            candado.bind(("127.0.0.1", PUERTO_CANDADO))
            candado.listen(1)
            return candado
        except OSError:
            candado.close()
            if not avisado:
                log.info("Ya hay otro vigilante andando: espero por si se cierra")
                avisado = True
            time.sleep(30)


def _ejecutable_ollama() -> str | None:
    for ruta in (shutil.which("ollama"),
                 Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe",
                 Path(os.environ.get("ProgramFiles", "")) / "Ollama" / "ollama.exe"):
        if ruta and Path(ruta).is_file():
            return str(ruta)
    return None


def asegurar_ollama() -> None:
    """Ollama (los resúmenes) normalmente arranca al iniciar sesión en Windows. Si el server arrancó solo después de
    un reinicio, sin que nadie inicie sesión, lo arranca el vigilante."""
    if not config.RESUMEN_ACTIVO or not config.OLLAMA_URL.startswith(("http://127.0.0.1", "http://localhost")):
        return
    try:
        urllib.request.urlopen(config.OLLAMA_URL, timeout=3).close()
        return
    except Exception:
        pass
    ejecutable = _ejecutable_ollama()
    if not ejecutable:
        return
    log.info("Ollama no estaba andando: lo arranco")
    opciones = {"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS} if os.name == "nt" else {}
    subprocess.Popen([ejecutable, "serve"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, **opciones)


# Tailscale (27-dic-2026, pedido de Hernán): la raíz de https://<server>.ts.net la usa Vigilancia (cámaras), así que
# Transcribir va en su propia puerta, la 8443: https://<server>.ts.net:8443. El vigilante la deja puesta sola si falta.
# Nunca toca la raíz (443) ni otras puertas. TAILSCALE_PUERTO=no la apaga.
TAILSCALE_PUERTO = os.environ.get("TAILSCALE_PUERTO", "8443").strip()


def _ejecutable_tailscale() -> str | None:
    for ruta in (shutil.which("tailscale"),
                 Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tailscale" / "tailscale.exe"):
        if ruta and Path(ruta).is_file():
            return str(ruta)
    return None


def tailscale_puerta_lista(estado: dict, puerta: str, puerto_local: int) -> bool:
    """True si `tailscale serve status --json` ya manda la puerta `puerta` a este server (127.0.0.1:puerto_local)."""
    for host, web in (estado.get("Web") or {}).items():
        if not str(host).endswith(":" + puerta):
            continue
        for manejador in ((web or {}).get("Handlers") or {}).values():
            proxy = str((manejador or {}).get("Proxy") or "")
            if proxy.rstrip("/").endswith(f":{puerto_local}"):
                return True
    return False


_tailscale_avisado = False


def asegurar_tailscale() -> None:
    """Deja publicada la puerta TAILSCALE_PUERTO de Tailscale hacia la API (solo dentro de la red de Tailscale)."""
    global _tailscale_avisado
    if os.name != "nt" or not TAILSCALE_PUERTO.isdigit():
        return
    ejecutable = _ejecutable_tailscale()
    if not ejecutable:
        return
    try:
        r = subprocess.run([ejecutable, "serve", "status", "--json"], capture_output=True, text=True, timeout=30,
                           encoding="utf-8", errors="replace")
        estado = json.loads(r.stdout or "{}") if r.returncode == 0 else {}
        if tailscale_puerta_lista(estado, TAILSCALE_PUERTO, config.PUERTO):
            guardar_estado(tailscale=f":{TAILSCALE_PUERTO}")
            return
        r = subprocess.run([ejecutable, "serve", "--bg", f"--https={TAILSCALE_PUERTO}",
                            f"http://127.0.0.1:{config.PUERTO}"], capture_output=True, text=True, timeout=60,
                           encoding="utf-8", errors="replace")
        if r.returncode != 0:
            raise RuntimeError((r.stderr or r.stdout).strip()[:300] or "tailscale serve falló")
        log.info("Tailscale: la app entra ahora por la puerta %s", TAILSCALE_PUERTO)
        guardar_estado(tailscale=f":{TAILSCALE_PUERTO}")
        _tailscale_avisado = False
    except Exception as e:
        if not _tailscale_avisado:
            log.warning("No pude dejar la puerta %s de Tailscale: %s", TAILSCALE_PUERTO, e)
            _tailscale_avisado = True
        guardar_estado(tailscale=f"error: {e}"[:300])


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.StreamHandler(), logging.FileHandler(config.DATOS / "actualizaciones.log", encoding="utf-8")],
    )
    candado = _un_solo_vigilante()  # noqa: F841 (se mantiene abierto mientras corre)
    asegurar_ollama()
    asegurar_tailscale()
    ultimo_ollama = time.time()
    server = Server()
    server.arrancar()
    proxima = time.time() + 60  # primera revisión al minuto de arrancar
    esperando_desde: float | None = None
    try:
        while True:
            time.sleep(5)
            server.revisar()
            if time.time() - ultimo_ollama > 300:
                ultimo_ollama = time.time()
                asegurar_ollama()
                asegurar_tailscale()
            pedido = PEDIDO.exists()
            if pedido:
                PEDIDO.unlink(missing_ok=True)
            if not pedido and (not ACTUALIZAR_SOLO or time.time() < proxima):
                continue
            proxima = time.time() + MINUTOS_ACTUALIZAR * 60
            try:
                cambio = hay_cambios()
                guardar_estado(ultima_revision=_ahora(), ultimo_error=None,
                               commit=git("rev-parse", "--short", "HEAD"))
            except Exception as e:
                log.warning("No pude revisar si hay cambios en GitHub: %s", e)
                guardar_estado(ultima_revision=_ahora(), ultimo_error=str(e)[:300])
                continue
            if not cambio:
                esperando_desde = None
                continue
            if server_ocupado():
                esperando_desde = esperando_desde or time.time()
                if time.time() - esperando_desde < HORAS_MAXIMAS_ESPERA * 3600:
                    log.info("Hay cambios nuevos pero el server está trabajando: actualizo cuando termine")
                    proxima = time.time() + 60
                    continue
            esperando_desde = None
            try:
                if actualizar(server, *cambio):
                    log.info("Cambió el vigilante: me reinicio con el código nuevo")
                    sys.exit(SALIDA_REINICIAR_VIGILANTE)
            except Exception as e:
                log.error("No pude actualizar: %s", e)
                guardar_estado(ultimo_error=f"No pude actualizar: {e}"[:300])
                if server.proceso is None or server.proceso.poll() is not None:
                    server.arrancar()
    finally:
        server.parar()


if __name__ == "__main__":
    main()
