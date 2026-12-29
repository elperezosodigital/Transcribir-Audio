"""Pruebas de lo que el server muestra sin sesión y de cuándo vencen las sesiones."""
import os
import sqlite3
import tempfile
import uuid

os.environ.setdefault("DATOS", tempfile.mkdtemp(prefix="transcribir-pruebas-"))
os.environ["HABLANTES_ACTIVO"] = "no"
os.environ["PLAUD_ACTIVO"] = "no"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from servidor import app as servidor_app, config, db  # noqa: E402

cli = TestClient(servidor_app.app)


@pytest.fixture()
def cabeceras():
    nombre = "u" + uuid.uuid4().hex[:8]
    db.crear_usuario(nombre, nombre, "contrasena123")
    r = cli.post("/api/login", json={"usuario": nombre, "contrasena": "contrasena123"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _sin_usar(cabeceras: dict, dias: int) -> None:
    """Hace de cuenta que la sesión se usó por última vez hace `dias` días."""
    huella = db.hashlib.sha256(cabeceras["Authorization"].removeprefix("Bearer ").encode()).hexdigest()
    with db._lock, db._con:
        assert db._con.execute("UPDATE sesiones SET usada_en=? WHERE token_hash=?", (db._hace(dias), huella)).rowcount == 1


@pytest.mark.parametrize("ruta", ["/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"])
def test_la_lista_tecnica_no_se_ve(ruta):
    assert cli.get(ruta).status_code == 404


def test_la_sesion_vence_sin_uso(cabeceras):
    assert cli.get("/api/yo", headers=cabeceras).status_code == 200
    _sin_usar(cabeceras, config.DIAS_SESION + 1)
    assert cli.get("/api/yo", headers=cabeceras).status_code == 401


def test_usarla_renueva_el_plazo(cabeceras):
    _sin_usar(cabeceras, config.DIAS_SESION - 1)
    r = cli.get("/api/yo", headers=cabeceras)
    assert r.status_code == 200 and "usada_en" not in r.json()
    ultima = db._con.execute("SELECT max(usada_en) FROM sesiones WHERE usuario_id=?", (r.json()["id"],)).fetchone()[0]
    assert ultima > db._hace(1)


def test_entrar_borra_las_vencidas(cabeceras):
    _sin_usar(cabeceras, config.DIAS_SESION + 1)
    nombre = "u" + uuid.uuid4().hex[:8]
    db.crear_usuario(nombre, nombre, "contrasena123")
    cli.post("/api/login", json={"usuario": nombre, "contrasena": "contrasena123"})
    assert db._con.execute("SELECT count(*) FROM sesiones WHERE usada_en < ?", (db._hace(config.DIAS_SESION),)).fetchone()[0] == 0


def test_actualizar_no_saca_a_nadie(tmp_path, monkeypatch):
    """Una base de antes, sin la columna y con una sesión muy vieja: la sesión sigue sirviendo."""
    base = tmp_path / "vieja.db"
    con = sqlite3.connect(base)
    con.executescript(db.ESQUEMA)
    con.execute("DROP TABLE sesiones")
    con.execute("CREATE TABLE sesiones (token_hash TEXT PRIMARY KEY, usuario_id INTEGER NOT NULL, creada_en TEXT NOT NULL)")
    con.execute("INSERT INTO sesiones VALUES ('x', 1, '2020-01-01T00:00:00+00:00')")
    con.commit()
    con.close()
    monkeypatch.setattr(config, "BASE", base)
    nueva = db.conectar()
    assert nueva.execute("SELECT usada_en FROM sesiones").fetchone()[0] > db._hace(1)
    nueva.close()
