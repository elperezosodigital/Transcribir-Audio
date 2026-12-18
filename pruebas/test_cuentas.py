"""Pruebas de conectar Plaud desde la app (con un CLI de Plaud de mentira) y de los usuarios creados por el admin."""
import os
import shutil
import stat
import tempfile
import uuid
from pathlib import Path

os.environ.setdefault("DATOS", tempfile.mkdtemp(prefix="transcribir-pruebas-"))
os.environ["HABLANTES_ACTIVO"] = "no"
os.environ["PLAUD_ACTIVO"] = "no"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from servidor import app as servidor_app, db, plaud  # noqa: E402

# Imita a `plaud login`: abre el navegador con el paquete "open" (que el server cambia por uno que solo
# escribe la dirección), espera la respuesta en localhost:8199 y guarda la sesión en ~/.plaud.
PLAUD_FALSO = r"""
import open from "open";
import http from "node:http";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
const estado = "estado" + process.pid;
const srv = http.createServer((req, res) => {
  const u = new URL(req.url, "http://localhost");
  if (u.searchParams.get("state") !== estado) { res.end("neutral"); return; }
  if (u.searchParams.get("error")) { res.writeHead(400); res.end("denegado"); process.exit(5); }
  const dir = path.join(os.homedir(), ".plaud");
  fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(path.join(dir, "tokens-identity.json"), JSON.stringify({ code: u.searchParams.get("code") }));
  res.end("ok");
  srv.close();
  setTimeout(() => process.exit(0), 50);
});
srv.listen(8199, "127.0.0.1", () => {
  open(`https://mcp.plaud.ai/authorize?client_id=x&state=${estado}`).catch(() => console.log("no se pudo abrir"));
});
"""


@pytest.fixture()
def plaud_falso(tmp_path, monkeypatch):
    if not shutil.which("node"):
        pytest.skip("hace falta node")
    (tmp_path / "falso.mjs").write_text(PLAUD_FALSO)
    ejecutable = tmp_path / "plaud"
    ejecutable.write_text(f'#!/bin/sh\nexec node "{tmp_path / "falso.mjs"}" "$@"\n')
    ejecutable.chmod(ejecutable.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setattr(plaud, "_ejecutable", lambda: str(ejecutable))


def _sesion(cli: TestClient, usuario: str, contrasena: str = "contrasena123") -> dict:
    r = cli.post("/api/login", json={"usuario": usuario, "contrasena": contrasena})
    assert r.status_code == 200, r.text
    return r.json()


def _usuario(es_admin: bool = False) -> str:
    nombre = "u" + uuid.uuid4().hex[:8]
    db.crear_usuario(nombre, nombre, "contrasena123", es_admin=es_admin)
    return nombre


def _cab(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_conectar_plaud_desde_la_app(plaud_falso):
    cli = TestClient(servidor_app.app)
    nombre = _usuario()
    token = _sesion(cli, nombre)["token"]
    assert not plaud.conectado(nombre)

    url = cli.post("/api/plaud/conectar", headers=_cab(token)).json()["url"]
    assert url.startswith("https://mcp.plaud.ai/authorize")
    estado = url.split("state=")[1]

    # una dirección de otro inicio de sesión no sirve
    r = cli.post("/api/plaud/terminar", headers=_cab(token),
                 json={"url": "http://localhost:8199/auth/callback?code=x&state=otro"})
    assert r.status_code == 409

    r = cli.post("/api/plaud/terminar", headers=_cab(token),
                 json={"url": f"http://localhost:8199/auth/callback?code=codigo1&state={estado}"})
    assert r.status_code == 200, r.text
    assert plaud.conectado(nombre)  # queda en la carpeta del usuario con sesión en la app
    assert "codigo1" in next((plaud.carpeta_usuario(nombre) / ".plaud").glob("tokens*.json")).read_text()
    assert cli.get("/api/yo", headers=_cab(token)).json()["plaud_conectado"]

    # cambiar de cuenta: la sesión nueva reemplaza a la anterior
    url = cli.post("/api/plaud/conectar", headers=_cab(token)).json()["url"]
    estado = url.split("state=")[1]
    cli.post("/api/plaud/terminar", headers=_cab(token),
             json={"url": f"http://localhost:8199/auth/callback?code=codigo2&state={estado}"})
    assert "codigo2" in next((plaud.carpeta_usuario(nombre) / ".plaud").glob("tokens*.json")).read_text()

    assert cli.delete("/api/plaud", headers=_cab(token)).status_code == 200
    assert not plaud.conectado(nombre)


def test_otro_usuario_no_puede_terminar_el_intento_ajeno(plaud_falso):
    cli = TestClient(servidor_app.app)
    a, b = _usuario(), _usuario()
    ta, tb = _sesion(cli, a)["token"], _sesion(cli, b)["token"]
    url = cli.post("/api/plaud/conectar", headers=_cab(ta)).json()["url"]
    estado = url.split("state=")[1]
    # mientras a está conectando, b tiene que esperar
    assert cli.post("/api/plaud/conectar", headers=_cab(tb)).status_code == 409
    r = cli.post("/api/plaud/terminar", headers=_cab(tb),
                 json={"url": f"http://localhost:8199/auth/callback?code=c&state={estado}"})
    assert r.status_code == 409
    assert not plaud.conectado(b)
    # si a no da permiso en Plaud, no queda conectado
    r = cli.post("/api/plaud/terminar", headers=_cab(ta),
                 json={"url": f"http://localhost:8199/auth/callback?error=access_denied&state={estado}"})
    assert r.status_code == 409 and "permiso" in r.json()["detail"]
    assert not plaud.conectado(a)


def test_admin_crea_usuario_que_cambia_la_contrasena_al_entrar():
    cli = TestClient(servidor_app.app)
    admin = _usuario(es_admin=True)
    comun = _usuario()
    ta, tc = _sesion(cli, admin)["token"], _sesion(cli, comun)["token"]

    nuevo = {"usuario": "Jessi" + uuid.uuid4().hex[:4], "nombre": "Jessi", "contrasena": "temporal123"}
    assert cli.post("/api/usuarios", headers=_cab(tc), json=nuevo).status_code == 403  # solo el admin
    assert cli.post("/api/usuarios", headers=_cab(ta), json={**nuevo, "usuario": "../x"}).status_code == 400
    r = cli.post("/api/usuarios", headers=_cab(ta), json=nuevo)
    assert r.status_code == 201, r.text
    creado = r.json()
    assert creado["usuario"] == nuevo["usuario"].lower() and creado["cambiar_contrasena"]
    assert cli.post("/api/usuarios", headers=_cab(ta), json=nuevo).status_code == 400  # repetido
    assert any(u["usuario"] == creado["usuario"] for u in cli.get("/api/usuarios", headers=_cab(ta)).json())

    sesion = _sesion(cli, creado["usuario"], "temporal123")
    assert sesion["cambiar_contrasena"] is True
    r = cli.post("/api/contrasena", headers=_cab(sesion["token"]), json={"actual": "temporal123", "nueva": "propia12345"})
    assert r.status_code == 200
    assert _sesion(cli, creado["usuario"], "propia12345")["cambiar_contrasena"] is False

    # se olvidó la contraseña: el admin pone una temporal y la tiene que cambiar otra vez
    assert cli.post(f"/api/usuarios/{creado['id']}/contrasena", headers=_cab(ta),
                    json={"contrasena": "otra12345"}).status_code == 200
    assert _sesion(cli, creado["usuario"], "otra12345")["cambiar_contrasena"] is True


def test_cuenta_plaud_vieja_no_se_confunde_con_sesion_vencida():
    # Lo que contesta `plaud recordings list` con una cuenta de Plaud vieja (enlace "Portal"): la sesión está bien
    portal = ("✗ [PERMISSION_DENIED] list_recordings is unavailable through this connection's legacy Portal "
              "authorization. Use plaud files instead. If your account is already upgraded to 4.0, run `plaud login` "
              "again to establish a new authorization. Otherwise, upgrade in the Plaud app before logging in again.")
    assert not plaud._es_sesion_vencida(portal)
    assert not plaud._es_sesion_vencida("✗ [UNSUPPORTED] plaud files is not available with the identity link. "
                                        "Use: plaud recordings list --start-date <epoch_ms>")
    assert plaud._es_sesion_vencida("✗ [AUTH_FAILED] Token invalid or expired. Run `plaud login`.")


def test_con_cuenta_vieja_usa_el_modo_portal(monkeypatch):
    salidas = {
        "recordings": (1, "✗ [PERMISSION_DENIED] list_recordings is unavailable through this connection's legacy "
                          "Portal authorization. If your account is already upgraded to 4.0, run `plaud login` again."),
        "files": (0, "\nFiles on this page: 1\n\n  ID                                  NAME                                  "
                     "DATE          DURATION\n  " + "─" * 98 + "\n  abc123                              "
                     "Reunion Kamal                         2026-12-17    12m05s\n\nPage 1\n"),
    }

    class Proc:
        def __init__(self, codigo, salida):
            self.returncode, self.stdout, self.stderr = codigo, salida, ""

    monkeypatch.setattr(plaud, "_ejecutable", lambda: "plaud")
    monkeypatch.setattr(plaud.subprocess, "run", lambda args, **kw: Proc(*salidas[args[1]]))
    plaud._modo.pop("viejo", None)
    lista = plaud.grabaciones_recientes("viejo")
    assert [(g.id, g.titulo) for g in lista] == [("abc123", "Reunion Kamal")]
    assert plaud._modo["viejo"] == "portal"
