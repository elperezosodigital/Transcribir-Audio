"""Subir un audio de a pedazos: por el túnel de Cloudflare un pedido no puede pasar de 100 MB."""
import os
import tempfile
import time
import uuid

os.environ.setdefault("DATOS", tempfile.mkdtemp(prefix="transcribir-pruebas-"))
os.environ["HABLANTES_ACTIVO"] = "no"
os.environ["PLAUD_ACTIVO"] = "no"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from servidor import app as servidor_app, config, db  # noqa: E402

cli = TestClient(servidor_app.app)


def _entrar():
    nombre = "u" + uuid.uuid4().hex[:8]
    db.crear_usuario(nombre, nombre, "contrasena123")
    r = cli.post("/api/login", json={"usuario": nombre, "contrasena": "contrasena123"})
    return {"Authorization": f"Bearer {r.json()['token']}"}


@pytest.fixture()
def cab():
    return _entrar()


@pytest.fixture()
def ruta():
    return f"/api/subidas/{uuid.uuid4()}"


def _fin(n, **mas):
    return {"archivo": "clase 1.m4a", "bytes": n, **mas}


def test_en_pedazos_queda_igual(cab, ruta):
    datos = os.urandom(5_000_000)
    assert cli.get(ruta, headers=cab).json() == {"recibido": 0, "id": None}
    for i in range(0, len(datos), 2_000_000):  # más de 1 MB por pedido
        r = cli.put(ruta, params={"desde": i}, content=datos[i:i + 2_000_000], headers=cab)
        assert r.status_code == 200, r.text
    r = cli.post(ruta + "/terminar", headers=cab, json=_fin(
        len(datos), titulo="Fonética", notas="ver tabla", marcas=[{"seg": 9, "nota": "b"}, {"seg": 2, "nota": "a"}]))
    assert r.status_code == 201, r.text
    id_ = r.json()["id"]
    with open(db.cruda(id_)["archivo_audio"], "rb") as f:
        assert f.read() == datos
    d = cli.get(f"/api/reuniones/{id_}", headers=cab).json()
    assert (d["titulo"], d["notas"], [m["seg"] for m in d["marcas"]]) == ("Fonética", "ver tabla", [2, 9])
    assert not list(config.SUBIDAS.glob(f"*{ruta.split('/')[-1]}*"))
    # si la respuesta se perdió y la app repite, es la misma reunión
    assert cli.post(ruta + "/terminar", headers=cab, json=_fin(len(datos))).json()["id"] == id_
    assert cli.get(ruta, headers=cab).json()["id"] == id_


def test_pedazo_repetido_o_salteado_no_arruina_el_audio(cab, ruta):
    assert cli.put(ruta, params={"desde": 0}, content=b"abc", headers=cab).status_code == 200
    for desde in (0, 2, 7, -1):
        assert cli.put(ruta, params={"desde": desde}, content=b"zzz", headers=cab).status_code == 409
    assert cli.get(ruta, headers=cab).json()["recibido"] == 3


def test_no_termina_si_falta_algo(cab, ruta):
    assert cli.post(ruta + "/terminar", headers=cab, json=_fin(5)).status_code == 400
    cli.put(ruta, params={"desde": 0}, content=b"abc", headers=cab)
    assert cli.post(ruta + "/terminar", headers=cab, json=_fin(5)).status_code == 409
    assert cli.post(ruta + "/terminar", headers=cab, json={**_fin(3), "archivo": "x.exe"}).status_code == 400
    assert cli.post(ruta + "/terminar", headers=cab, json=_fin(3)).status_code == 201


def test_cada_usuario_lo_suyo_y_con_sesion(cab, ruta):
    cli.put(ruta, params={"desde": 0}, content=b"abc", headers=cab)
    assert cli.get(ruta, headers=_entrar()).json()["recibido"] == 0
    assert cli.get(ruta).status_code == 401
    assert cli.put(ruta, params={"desde": 0}, content=b"abc").status_code == 401
    assert cli.put("/api/subidas/..%2Fx", params={"desde": 0}, content=b"a", headers=cab).status_code in (404, 405, 422)


def test_topes(cab, ruta, monkeypatch):
    assert cli.put(ruta, params={"desde": 0}, content=b"x" * (servidor_app.MAX_PEDAZO + 1), headers=cab).status_code == 413
    monkeypatch.setattr(config, "MAX_SUBIDA_MB", 1)
    assert cli.put(ruta, params={"desde": 0}, content=b"x" * (2 << 20), headers=cab).status_code == 413


def test_borra_las_que_quedaron_a_medias(cab, ruta):
    vieja, nueva = (config.SUBIDAS / f"9_{uuid.uuid4()}.parte" for _ in range(2))
    for p in (vieja, nueva):
        p.write_bytes(b"x")
    hace = time.time() - (servidor_app.DIAS_SUBIDA_A_MEDIAS + 1) * 86400
    os.utime(vieja, (hace, hace))
    cli.put(ruta, params={"desde": 0}, content=b"abc", headers=cab)
    assert not vieja.exists() and nueva.exists()
