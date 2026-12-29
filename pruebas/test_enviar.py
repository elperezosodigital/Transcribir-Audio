"""Pruebas del envío a la app de estudio, contra un server de mentira en esta misma máquina."""
import json
import os
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

os.environ.setdefault("DATOS", tempfile.mkdtemp(prefix="transcribir-pruebas-"))
os.environ.setdefault("PLAUD_ACTIVO", "no")

import pytest  # noqa: E402

from servidor import config, db, enviar  # noqa: E402

SEGMENTOS = [{"inicio": 0.0, "fin": 4.0, "texto": "Hoy vemos el fonema /ɲ/.", "hablante": 0},
             {"inicio": 4.0, "fin": 6.0, "texto": "¿Entra en el parcial?", "hablante": 1}]


@pytest.fixture()
def estudio(monkeypatch):
    recibido, responde = [], {"codigo": 200}

    class Mentira(BaseHTTPRequestHandler):
        def do_POST(self):
            cuerpo = self.rfile.read(int(self.headers["Content-Length"]))
            recibido.append((self.headers["Authorization"], json.loads(cuerpo)))
            self.send_response(responde["codigo"])
            self.end_headers()

        def log_message(self, *a):
            pass

    s = HTTPServer(("127.0.0.1", 0), Mentira)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    nombre = "jesi" + os.urandom(4).hex()
    db.crear_usuario(nombre, "Jesi", "clave-larga-1")
    monkeypatch.setattr(config, "ESTUDIO_URL", f"http://127.0.0.1:{s.server_port}/api/clases")
    monkeypatch.setattr(config, "ESTUDIO_CLAVE", "secreta")
    monkeypatch.setattr(config, "ESTUDIO_USUARIO", nombre)
    s.recibido, s.responde, s.usuario_id = recibido, responde, db.usuario_por_nombre(nombre)["id"]
    yield s
    s.shutdown()


def clase(usuario_id, estado="listo", segmentos=SEGMENTOS):
    id_ = db.crear(usuario_id, "plaud", f"prueba:{os.urandom(6).hex()}", "Fonética", "2026-12-16T20:30:00+00:00", 6, None)
    db.actualizar(id_, segmentos=segmentos, hablantes={"0": "Profe"}, resumen="## Resumen", estado=estado)
    return id_


def test_manda_una_vez_con_clave_y_nombres(estudio):
    id_ = clase(estudio.usuario_id)
    assert enviar.enviar_pendientes() == 1
    assert enviar.enviar_pendientes() == 0
    clave, d = estudio.recibido[0]
    assert clave == "Bearer secreta" and len(estudio.recibido) == 1
    assert d["id"] == f"transcribir-{id_}" and d["titulo"] == "Fonética" and d["resumen"] == "## Resumen"
    assert [s["hablante"] for s in d["segmentos"]] == ["Profe", "Persona 2"]
    assert "ɲ" in d["segmentos"][0]["texto"]


def test_no_manda_lo_de_otros_ni_lo_que_no_esta_listo(estudio):
    otro = "otro" + os.urandom(4).hex()
    db.crear_usuario(otro, "Otro", "clave-larga-1")
    clase(db.usuario_por_nombre(otro)["id"])
    clase(estudio.usuario_id, estado="resumiendo")
    clase(estudio.usuario_id, estado="borrada")
    clase(estudio.usuario_id, segmentos=[])
    assert enviar.enviar_pendientes() == 0 and estudio.recibido == []


def test_vuelve_a_mandar_si_cambia_el_texto_pero_no_por_otra_cosa(estudio, monkeypatch):
    id_ = clase(estudio.usuario_id)
    enviar.enviar_pendientes()
    monkeypatch.setattr(db, "_ahora", lambda: "2030-01-01T00:00:00+00:00")
    db.actualizar(id_, notas="algo privado")
    assert enviar.enviar_pendientes() == 0
    monkeypatch.setattr(db, "_ahora", lambda: "2030-01-01T00:00:01+00:00")
    db.actualizar(id_, titulo="Fonología")
    assert enviar.enviar_pendientes() == 1
    assert estudio.recibido[-1][1]["titulo"] == "Fonología"


def test_si_falla_espera_y_reintenta(estudio):
    clase(estudio.usuario_id)
    estudio.responde["codigo"] = 503
    assert enviar.enviar_pendientes(ahora=1000) == 0
    estudio.responde["codigo"] = 200
    assert enviar.enviar_pendientes(ahora=1030) == 0 and len(estudio.recibido) == 1
    assert enviar.enviar_pendientes(ahora=1061) == 1


def test_configuracion(estudio, monkeypatch):
    assert enviar.problema_de_configuracion() is None
    monkeypatch.setattr(config, "ESTUDIO_URL", "http://ejemplo.com/api")
    assert "https" in enviar.problema_de_configuracion()
    monkeypatch.setattr(config, "ESTUDIO_CLAVE", "")
    assert "ESTUDIO_CLAVE" in enviar.problema_de_configuracion()
