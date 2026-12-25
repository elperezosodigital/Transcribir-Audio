"""Pruebas de la actualización sola desde GitHub (con un repo git de mentira en una carpeta temporal)."""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("DATOS", tempfile.mkdtemp(prefix="transcribir-pruebas-"))
os.environ["HABLANTES_ACTIVO"] = "no"
os.environ["PLAUD_ACTIVO"] = "no"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from servidor import app as servidor_app, config, db, procesar, vigilante  # noqa: E402


def sh(carpeta: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=carpeta, check=True, capture_output=True, text=True).stdout.strip()


def commit(carpeta: Path, archivo: str, texto: str) -> None:
    (carpeta / archivo).parent.mkdir(parents=True, exist_ok=True)
    (carpeta / archivo).write_text(texto)
    sh(carpeta, "add", archivo)
    sh(carpeta, "-c", "user.name=p", "-c", "user.email=p@p", "commit", "-qm", f"cambia {archivo}")


@pytest.fixture()
def repos(tmp_path, monkeypatch):
    """Un 'GitHub' (origen), la carpeta del server (clon) y otra copia para subir cambios."""
    origen = tmp_path / "origen.git"
    sh(tmp_path, "init", "-q", "--bare", "-b", "main", str(origen))
    autor = tmp_path / "autor"
    sh(tmp_path, "clone", "-q", str(origen), str(autor))
    sh(autor, "checkout", "-q", "-b", "main")
    commit(autor, "requirements.txt", "fastapi\n")
    sh(autor, "push", "-q", "-u", "origin", "main")
    server = tmp_path / "server"
    sh(tmp_path, "clone", "-q", str(origen), str(server))
    monkeypatch.setattr(config, "RAIZ", server)
    return autor, server


class ServerDeMentira:
    def __init__(self):
        self.eventos = []
        self.proceso = None

    def parar(self):
        self.eventos.append("parar")

    def arrancar(self):
        self.eventos.append("arrancar")


def test_sin_cambios(repos):
    assert vigilante.hay_cambios() is None


def test_actualiza_y_reinicia(repos, monkeypatch):
    autor, server = repos
    commit(autor, "servidor/algo.py", "x = 1\n")
    sh(autor, "push", "-q")
    cambio = vigilante.hay_cambios()
    assert cambio is not None
    s = ServerDeMentira()
    assert vigilante.actualizar(s, *cambio) is False
    assert (server / "servidor/algo.py").exists()
    assert s.eventos == ["parar", "arrancar"]
    assert vigilante.hay_cambios() is None


def test_instala_paquetes_si_cambia_requirements(repos, monkeypatch):
    autor, server = repos
    commit(autor, "requirements.txt", "fastapi\nhttpx\n")
    sh(autor, "push", "-q")
    cambio = vigilante.hay_cambios()
    llamados = []
    original = subprocess.run

    def run(args, **k):
        if "pip" in args:
            llamados.append(args)
            return subprocess.CompletedProcess(args, 0, "", "")
        return original(args, **k)

    monkeypatch.setattr(vigilante.subprocess, "run", run)
    vigilante.actualizar(ServerDeMentira(), *cambio)
    assert llamados and llamados[0][1:4] == ["-m", "pip", "install"]


def test_cambio_del_vigilante_pide_reiniciarlo(repos):
    autor, _ = repos
    commit(autor, "servidor/vigilante.py", "# nuevo\n")
    sh(autor, "push", "-q")
    s = ServerDeMentira()
    assert vigilante.actualizar(s, *vigilante.hay_cambios()) is True
    assert s.eventos == ["parar"]  # el server arranca de nuevo con el vigilante nuevo


def test_cambios_locales_mas_nuevos_no_cuentan(repos):
    _, server = repos
    commit(server, "local.txt", "solo en el server\n")
    assert vigilante.hay_cambios() is None


@pytest.fixture()
def cliente():
    nombre = "v" + os.urandom(4).hex()
    db.crear_usuario(nombre, "Prueba", "clave-larga-1")
    token, _ = db.iniciar_sesion(nombre, "clave-larga-1")
    c = TestClient(servidor_app.app)
    c.headers["Authorization"] = f"Bearer {token}"
    return c


def test_endpoints_de_version(cliente, monkeypatch):
    monkeypatch.setitem(procesar.estado, "trabajando_en", "Cocina Kamal")
    assert TestClient(servidor_app.app).get("/api/ocupado").json() == {"ocupado": True}
    monkeypatch.setitem(procesar.estado, "trabajando_en", None)
    assert cliente.get("/api/ocupado").json() == {"ocupado": False}

    v = cliente.get("/api/version").json()
    assert v["app_build"] >= 1 and v["app_version"]
    assert TestClient(servidor_app.app).get("/api/version").status_code == 401

    vigilante.PEDIDO.unlink(missing_ok=True)
    assert cliente.post("/api/actualizar").json() == {"ok": True}
    assert vigilante.PEDIDO.exists()
    vigilante.PEDIDO.unlink()


def test_no_corren_dos_vigilantes_a_la_vez(monkeypatch):
    import socket as _socket
    with _socket.socket() as libre:
        libre.bind(("127.0.0.1", 0))
        puerto = libre.getsockname()[1]
    monkeypatch.setattr(vigilante, "PUERTO_CANDADO", puerto)
    primero = vigilante._un_solo_vigilante()
    esperas = []

    def dormir(seg):
        esperas.append(seg)
        primero.close()  # el primero se cierra mientras el segundo espera

    monkeypatch.setattr(vigilante.time, "sleep", dormir)
    segundo = vigilante._un_solo_vigilante()  # espera y toma el control cuando el otro se cierra
    assert esperas == [30]
    segundo.close()


def test_arranca_ollama_si_no_anda(monkeypatch, tmp_path):
    arrancados = []
    falso = tmp_path / "ollama.exe"
    falso.write_text("")
    monkeypatch.setattr(config, "RESUMEN_ACTIVO", True)
    monkeypatch.setattr(config, "OLLAMA_URL", "http://127.0.0.1:9")  # nada escucha ahí
    monkeypatch.setattr(vigilante, "_ejecutable_ollama", lambda: str(falso))
    monkeypatch.setattr(vigilante.subprocess, "Popen", lambda args, **kw: arrancados.append(args))
    vigilante.asegurar_ollama()
    assert arrancados == [[str(falso), "serve"]]


def test_el_server_toma_los_cambios_del_env_sin_reiniciar_el_vigilante(tmp_path):
    """El vigilante lee el .env al arrancar. Si después cambia el .env, el próximo arranque del server usa lo nuevo."""
    paquete = tmp_path / "servidor"
    paquete.mkdir()
    (paquete / "__init__.py").write_text("")
    for archivo in ("config.py", "vigilante.py"):
        shutil.copy(Path(vigilante.__file__).parent / archivo, paquete / archivo)
    (paquete / "app.py").write_text(  # server de mentira: anota el modelo que le tocó
        "import os\nfrom . import config\n"
        "print(config.MODELO_WHISPER, os.environ['TRANSCRIBIR_VIGILADO'], flush=True)\n")
    (tmp_path / ".env").write_text("MODELO_WHISPER=small\nDATOS=datos\n")
    programa = (
        "from pathlib import Path\nfrom servidor import vigilante\ns = vigilante.Server()\n"
        "s.arrancar(); s.proceso.wait(30)\n"
        "Path('.env').write_text('MODELO_WHISPER=medium\\nDATOS=datos\\n')\n"
        "s.arrancar(); s.proceso.wait(30)\n")
    entorno = {k: v for k, v in os.environ.items() if k not in ("MODELO_WHISPER", "DATOS")}
    r = subprocess.run([sys.executable, "-c", programa], cwd=tmp_path, env=entorno, capture_output=True, text=True,
                       timeout=60)
    assert r.stdout.split("\n")[:2] == ["small 1", "medium 1"], r.stderr
