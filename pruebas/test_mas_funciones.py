"""Pruebas de fotos, voces, preguntas sobre todo, audios (borrar, unir, limpiar) e instrucciones por cliente."""
import json
import os
import subprocess
import tempfile

os.environ.setdefault("DATOS", tempfile.mkdtemp(prefix="transcribir-pruebas-"))
os.environ["HABLANTES_ACTIVO"] = "no"
os.environ["PLAUD_ACTIVO"] = "no"

import numpy as np  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from servidor import app as servidor_app, config, db, hablantes, preguntar_todo, procesar, resumen  # noqa: E402
from servidor.transcribir import cargar_audio  # noqa: E402

SEGMENTOS = [
    {"inicio": 0.0, "fin": 4.0, "texto": "The backsplash tile will be white subway tile.", "hablante": 0},
    {"inicio": 4.0, "fin": 9.0, "texto": "Great, and the faucet in brushed gold.", "hablante": 1},
]


@pytest.fixture()
def cliente(monkeypatch):
    llamadas = []

    def chat_de_mentira(mensajes, como_json=False, esquema=None, temperatura=0.2):
        llamadas.append(mensajes[-1]["content"])
        if esquema is preguntar_todo.ESQUEMA_CLAVES:
            return json.dumps({"palabras": ["tile", "azulejo", "backsplash"]})
        return "El azulejo es blanco tipo subway, según «Cocina Kamal» [00:00]."

    monkeypatch.setattr(resumen, "_chat", chat_de_mentira)
    monkeypatch.setattr(resumen, "disponible", lambda: True)
    monkeypatch.setattr(procesar, "avisar_trabajo_nuevo", lambda: None)
    monkeypatch.setattr(procesar, "avisar_pregunta", lambda: None)
    nombre = "m" + os.urandom(4).hex()
    db.crear_usuario(nombre, "Prueba", "clave-larga-1")
    token, _ = db.iniciar_sesion(nombre, "clave-larga-1")
    c = TestClient(servidor_app.app)
    c.headers["Authorization"] = f"Bearer {token}"
    c.usuario = db.usuario_por_nombre(nombre)
    c.llamadas = llamadas
    return c


def reunion(c, titulo="Cocina Kamal", audio=None, **campos) -> int:
    id_ = db.crear(c.usuario["id"], "subida", f"prueba:{os.urandom(6).hex()}", titulo, "2026-12-10T15:00:00+00:00", 9, audio)
    db.actualizar(id_, **{"segmentos": SEGMENTOS, "estado": "listo", **campos})
    return id_


def tono(nombre: str, segundos: int = 2) -> str:
    ruta = config.AUDIOS / nombre
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"sine=frequency=440:duration={segundos}",
                    str(ruta)], check=True)
    return str(ruta)


def test_fotos(cliente):
    id_ = reunion(cliente)
    r = cliente.post(f"/api/reuniones/{id_}/fotos", files={"archivo": ("pizarron.jpg", b"\xff\xd8foto", "image/jpeg")},
                     data={"seg": "65.5", "nota": "medidas"})
    assert r.status_code == 201
    foto = r.json()["id"]
    assert cliente.get(f"/api/reuniones/{id_}").json()["fotos"] == [{"id": foto, "seg": 65.5, "nota": "medidas"}]
    assert cliente.get(f"/api/fotos/{foto}").content == b"\xff\xd8foto"
    assert cliente.post(f"/api/reuniones/{id_}/fotos", files={"archivo": ("x.exe", b"x", "application/octet-stream")}).status_code == 400
    assert cliente.delete(f"/api/fotos/{foto}").status_code == 200
    assert cliente.get(f"/api/fotos/{foto}").status_code == 404


def test_recordar_voces(cliente):
    rng = np.random.default_rng(0)
    hernan, kamal = rng.normal(size=192), rng.normal(size=192)
    voces = {"0": list(hernan + rng.normal(scale=0.1, size=192)), "1": list(kamal)}
    id_ = reunion(cliente, voces=voces)
    assert cliente.get(f"/api/reuniones/{id_}").json()["voces_reconocibles"] == ["0", "1"]
    cliente.patch(f"/api/reuniones/{id_}", json={"hablantes": {"0": "Hernán"}})
    assert cliente.get("/api/voces").json() == [{"nombre": "Hernán", "muestras": 1}]
    # en una grabación nueva, una voz parecida sale con su nombre y una distinta no
    conocidas = db.voces_conocidas(cliente.usuario["id"])
    nuevas = {"0": list(rng.normal(size=192)), "1": list(hernan + rng.normal(scale=0.2, size=192))}
    assert hablantes.reconocer(nuevas, conocidas, 0.6) == {"1": "Hernán"}
    # volver a guardar el mismo nombre no suma otra muestra; otra reunión sí
    cliente.patch(f"/api/reuniones/{id_}", json={"hablantes": {"0": "Hernán"}})
    otra = reunion(cliente, voces={"0": list(hernan)})
    cliente.patch(f"/api/reuniones/{otra}", json={"hablantes": {"0": "Hernán"}})
    assert cliente.get("/api/voces").json() == [{"nombre": "Hernán", "muestras": 2}]
    assert cliente.delete("/api/voces/Hernán").status_code == 200
    assert cliente.get("/api/voces").json() == []


def test_un_nombre_no_se_usa_dos_veces():
    v = list(np.ones(10))
    assert hablantes.reconocer({"0": v, "1": v}, [{"nombre": "Ana", "vector": v}], 0.6) in ({"0": "Ana"}, {"1": "Ana"})


def test_preguntas_sobre_todo(cliente):
    id_ = reunion(cliente)
    reunion(cliente, titulo="Baño Naveen", segmentos=[{"inicio": 0, "fin": 2, "texto": "Shower glass door."}])
    assert cliente.post("/api/preguntas", json={"pregunta": "¿Qué azulejo eligió Kamal?"}).status_code == 201
    p = db.preguntas_generales_pendientes()[-1]
    respuesta, fuentes = preguntar_todo.responder(p["usuario_id"], p["pregunta"])
    assert "subway" in respuesta and fuentes == [{"id": id_, "titulo": "Cocina Kamal", "inicio": 0.0}]
    assert "Baño Naveen" not in cliente.llamadas[-1]  # solo lee lo que habla del tema
    db.actualizar_pregunta_general(p["id"], respuesta=respuesta, fuentes=fuentes, estado="listo")
    lista = cliente.get("/api/preguntas").json()
    assert lista[-1]["fuentes"][0]["titulo"] == "Cocina Kamal" and lista[-1]["estado"] == "listo"
    assert cliente.delete("/api/preguntas").status_code == 200 and cliente.get("/api/preguntas").json() == []


def test_borrar_audio_y_audios_viejos(cliente):
    id_ = reunion(cliente, audio=tono("viejo.ogg"))
    afuera = tempfile.NamedTemporaryFile(suffix=".m4a", delete=False).name  # p. ej. la carpeta del celular
    otra = reunion(cliente, audio=afuera)
    assert procesar.borrar_audios_viejos(3) >= 1
    assert db.obtener(id_)["archivo_audio"] is None and not os.path.exists(config.AUDIOS / "viejo.ogg")
    assert db.obtener(otra)["archivo_audio"] == afuera and os.path.exists(afuera)  # lo de afuera no se toca
    assert cliente.delete(f"/api/reuniones/{id_}/audio").status_code == 409
    nueva = reunion(cliente, audio=tono("nuevo.ogg"))
    assert cliente.delete(f"/api/reuniones/{nueva}/audio").status_code == 200
    assert cliente.get(f"/api/reuniones/{nueva}").json()["tiene_audio"] is False


def test_unir(cliente):
    a = reunion(cliente, titulo="Parte 1", audio=tono("a.ogg", 2), marcas=[{"seg": 1.0, "nota": "uno"}], notas="nota 1")
    b = reunion(cliente, titulo="Parte 2", audio=tono("b.mp3", 3), marcas=[{"seg": 0.5, "nota": "dos"}])
    db.actualizar(a, duracion_seg=2)
    r = cliente.post("/api/reuniones/unir", json={"ids": [a, b]})
    assert r.status_code == 201
    d = db.obtener(r.json()["id"])
    assert d["titulo"] == "Parte 1 (unida)" and d["estado"] == "pendiente" and d["notas"] == "nota 1"
    assert d["marcas"] == [{"seg": 1.0, "nota": "uno"}, {"seg": 2.5, "nota": "dos"}]
    assert 4.5 < len(cargar_audio(d["archivo_audio"])) / 16000 < 5.5
    assert cliente.post("/api/reuniones/unir", json={"ids": [a]}).status_code == 400
    sin_audio = reunion(cliente)
    assert cliente.post("/api/reuniones/unir", json={"ids": [a, sin_audio]}).status_code == 409


def test_limpieza_de_audio(monkeypatch):
    ruta = tono("limpio.wav", 1)
    for limpiar, ruido in ((True, False), (True, True), (False, False)):
        monkeypatch.setattr(config, "LIMPIAR_AUDIO", limpiar)
        monkeypatch.setattr(config, "QUITAR_RUIDO", ruido)
        audio = cargar_audio(ruta)
        assert 0.9 < len(audio) / 16000 < 1.1 and np.abs(audio).max() > 0.01


def test_instrucciones_por_cliente(cliente):
    cid = cliente.post("/api/clientes", json={"nombre": "Kamal", "instrucciones": "Anotá siempre el color de cada material"}).json()["id"]
    assert cliente.get(f"/api/clientes/{cid}").json()["instrucciones"] == "Anotá siempre el color de cada material"
    id_ = reunion(cliente, cliente_id=cid)
    assert "Anotá siempre el color" in procesar.apuntes(db.obtener(id_))


# ---- Memoria: Whisper y el modelo del resumen no van cargados a la vez -------------------------

@pytest.mark.parametrize("falla", [False, True])
def test_libera_whisper_antes_del_resumen(cliente, monkeypatch, falla):
    pasos = []

    def transcribir_de_mentira(*_):
        pasos.append("transcribir")
        if falla:
            raise RuntimeError("audio roto")
        return SEGMENTOS, "en", 9.0

    monkeypatch.setattr(resumen, "liberar", lambda: pasos.append("soltar resumen"))
    monkeypatch.setattr(procesar, "transcribir", transcribir_de_mentira)
    monkeypatch.setattr(procesar, "liberar", lambda: pasos.append("soltar whisper"))
    monkeypatch.setattr(procesar, "resumir", lambda id_: pasos.append("resumir"))
    id_ = reunion(cliente, audio=tono(f"memoria_{falla}.wav"), segmentos=None, estado="pendiente")
    procesar.procesar(db.obtener(id_))
    assert pasos == ["soltar resumen", "transcribir", "soltar whisper"] + ([] if falla else ["resumir"])
    assert falla == (db.obtener(id_)["estado"] == "error")
