"""Pruebas de las funciones nuevas, con una IA de mentira (no hace falta Ollama ni Whisper).

Correr:  pip install pytest && python -m pytest pruebas
"""
import json
import os
import tempfile

os.environ["DATOS"] = tempfile.mkdtemp(prefix="transcribir-pruebas-")
os.environ["HABLANTES_ACTIVO"] = "no"
os.environ["PLAUD_ACTIVO"] = "no"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from servidor import app as servidor_app, db, extraer, procesar, resumen, vocabulario  # noqa: E402

SEGMENTOS = [
    {"inicio": 0.0, "fin": 4.0, "texto": "Hi Kamal, thanks for having me.", "hablante": 0},
    {"inicio": 4.0, "fin": 9.0, "texto": "We want the kitchen floor in calacata quartz.", "hablante": 1},
    {"inicio": 60.0, "fin": 66.0, "texto": "I will send the quote next Tuesday.", "hablante": 0},
    {"inicio": 120.0, "fin": 126.0, "texto": "La medición del baño queda pendiente.", "hablante": 0},
]

RESPUESTA_IA = {
    "tareas": [
        {"que": "Enviar la cotización", "quien": "Hernán", "cuando": "next Tuesday", "fecha": "2026-12-22", "linea": 2},
        {"que": "Enviar la cotización", "quien": "Hernán", "cuando": "", "fecha": "", "linea": 2},  # repetida
        {"que": "Medir el baño", "quien": "no queda claro", "cuando": "", "fecha": "31/12", "linea": 99},
    ],
    "decisiones": [{"texto": "Piso de la cocina en cuarzo calacata", "linea": 1}],
    "preguntas": [{"texto": "Falta la medición del baño", "linea": 3}],
    "fechas": [
        {"que": "Envío de la cotización", "cuando": "next Tuesday", "fecha": "2026-12-22", "hora": "9:30", "linea": 2},
        {"que": "Fecha vieja", "cuando": "", "fecha": "2020-01-01", "hora": "", "linea": 0},  # anterior: se descarta
    ],
    "capitulos": [{"titulo": "Cocina", "linea": 0}, {"titulo": "Saludo", "linea": 1}, {"titulo": "Baño", "linea": 3}],
    "datos": {"cliente": "Kamal", "direccion": "", "presupuesto": "", "precio_acordado": "", "plazos": "",
              "proxima_visita": "el martes", "ambientes": ["cocina", "baño"], "materiales": ["cuarzo calacata"], "medidas": []},
}


@pytest.fixture()
def cliente(monkeypatch):
    def chat_de_mentira(mensajes, como_json=False, esquema=None, temperatura=0.2):
        if esquema is extraer.ESQUEMA:
            return json.dumps(RESPUESTA_IA)
        if esquema is extraer.ESQUEMA_TITULO:
            return json.dumps({"titulo": "Cocina y baño de Kamal", "etiquetas": ["Cocina", "baño", "cocina"]})
        return "## Resumen\nHablaron de la cocina."

    monkeypatch.setattr(resumen, "_chat", chat_de_mentira)
    monkeypatch.setattr(resumen, "disponible", lambda: True)
    monkeypatch.setattr(resumen, "mapa_mental", lambda titulo, notas: None)
    monkeypatch.setattr(procesar, "avisar_trabajo_nuevo", lambda: None)
    monkeypatch.setattr(procesar, "avisar_pregunta", lambda: None)
    nombre = f"u{len(db.usuarios())}"
    db.crear_usuario(nombre, "Prueba", "clave-larga-1")
    token, _ = db.iniciar_sesion(nombre, "clave-larga-1")
    c = TestClient(servidor_app.app)
    c.headers["Authorization"] = f"Bearer {token}"
    c.usuario_id = db.usuario_por_nombre(nombre)["id"]
    return c


def reunion(c, titulo="2026-12-16 14:30:22", **campos) -> int:
    id_ = db.crear(c.usuario_id, "subida", f"prueba:{os.urandom(6).hex()}", titulo, "2026-12-16T20:30:00+00:00", 130, None)
    db.actualizar(id_, segmentos=SEGMENTOS, estado="resumiendo", **campos)
    return id_


def test_puntos_clave_y_pendientes(cliente):
    id_ = reunion(cliente)
    procesar.resumir(id_)
    d = cliente.get(f"/api/reuniones/{id_}").json()
    assert d["estado"] == "listo" and d["puntos_estado"] == "listo"
    assert d["titulo"] == "Cocina y baño de Kamal"  # el título de Plaud era solo la fecha
    assert d["etiquetas"] == ["cocina", "baño"]
    assert d["capitulos"] == [{"inicio": 0.0, "titulo": "Cocina"}, {"inicio": 120.0, "titulo": "Baño"}]
    assert d["datos"] == {"cliente": "Kamal", "proxima_visita": "el martes", "ambientes": ["cocina", "baño"],
                          "materiales": ["cuarzo calacata"]}
    assert tareas_cita(d) == ["I will send the quote next Tuesday.", None]
    tareas = [p for p in d["puntos"] if p["tipo"] == "tarea"]
    assert [(t["texto"], t["quien"], t["fecha"], t["inicio"]) for t in tareas] == [
        ("Enviar la cotización", "Hernán", "2026-12-22", 60.0), ("Medir el baño", None, None, None)]
    fechas = [p for p in d["puntos"] if p["tipo"] == "fecha"]
    assert [(f["fecha"], f["hora"]) for f in fechas] == [("2026-12-22", "09:30")]

    # tildar una tarea, y que siga tildada aunque se vuelvan a sacar los puntos
    assert cliente.patch(f"/api/puntos/{tareas[0]['id']}", json={"hecho": True}).status_code == 200
    manual = cliente.post(f"/api/reuniones/{id_}/puntos/nuevo", json={"texto": "Llamar al plomero", "fecha": "2026-12-20"})
    assert manual.status_code == 201
    assert [p["texto"] for p in cliente.get("/api/pendientes").json()] == ["Llamar al plomero", "Medir el baño"]
    assert cliente.post(f"/api/reuniones/{id_}/puntos").status_code == 200
    assert db.pendientes_de_puntos() == [id_]
    extraer.procesar(id_)
    todas = cliente.get("/api/pendientes", params={"todas": True}).json()
    assert {p["texto"]: p["hecho"] for p in todas} == {
        "Llamar al plomero": False, "Medir el baño": False, "Enviar la cotización": True}
    assert todas[0]["reunion"] == "Cocina y baño de Kamal"
    assert cliente.delete(f"/api/puntos/{manual.json()['id']}").status_code == 200


def tareas_cita(d):
    return [p["cita"] for p in d["puntos"] if p["tipo"] == "tarea"]


def test_un_titulo_puesto_a_mano_no_se_pisa(cliente):
    id_ = reunion(cliente, titulo="Visita a Kamal")
    procesar.resumir(id_)
    assert db.obtener(id_)["titulo"] == "Visita a Kamal"


@pytest.mark.parametrize("titulo,generico", [
    ("2026-12-16 14:30:22", True), ("grabacion-1766000000", True), ("Recording 12", True), ("Nota de voz", True),
    ("WhatsApp Audio 2026-12-01 at 10.30.00", True), ("Kamal meeting", False), ("Baño de visitas Naveen", False),
    ("Reunión 2 con Kamal", False),
])
def test_titulos_genericos(titulo, generico):
    assert extraer.titulo_generico(titulo) is generico


def test_no_ve_puntos_de_otro_usuario(cliente):
    otro = db.crear_usuario("ajeno" + os.urandom(3).hex(), "Otro", "clave-larga-2")
    id_ = db.crear(otro, "subida", f"prueba:{os.urandom(6).hex()}", "Ajena", None, None, None)
    punto = db.crear_punto(id_, otro, "tarea", "Secreto")
    assert cliente.patch(f"/api/puntos/{punto}", json={"hecho": True}).status_code == 404
    assert cliente.delete(f"/api/puntos/{punto}").status_code == 404
    assert cliente.get("/api/pendientes").json() == []
    assert cliente.post(f"/api/reuniones/{id_}/puntos").status_code == 404


def test_vocabulario_y_corregir(cliente):
    r = cliente.put("/api/vocabulario", json={"palabras": "Kamal, Calacatta\nKamal\nNaveen",
                                              "reemplazos": [{"de": "calacata", "a": "Calacatta"}, {"de": "", "a": "x"}]})
    assert r.json() == {"palabras": "Kamal\nCalacatta\nNaveen", "reemplazos": [{"de": "calacata", "a": "Calacatta"}]}
    corregidos, cambios = vocabulario.corregir_segmentos(SEGMENTOS, r.json()["reemplazos"])
    assert cambios == 1 and corregidos[1]["texto"] == "We want the kitchen floor in Calacatta quartz."
    assert vocabulario.reemplazar("calacatas y Calacata", r.json()["reemplazos"]) == ("calacatas y Calacatta", 1)

    cid = cliente.post("/api/clientes", json={"nombre": "Kamal", "idioma": "en", "palabras": "Bosch\nKamal"}).json()["id"]
    id_ = reunion(cliente, titulo="Kamal", resumen="Piso en quartz.", mapa={"texto": "quartz", "hijos": []}, cliente_id=cid)
    idioma, pista, reemplazos = procesar.ajustes_de_transcripcion(db._con.execute("SELECT * FROM reuniones WHERE id=?", (id_,)).fetchone())
    assert idioma == "en" and pista == "Bosch, Kamal, Calacatta, Naveen" and len(reemplazos) == 1

    db.crear_punto(id_, cliente.usuario_id, "decision", "Piso en quartz")
    r = cliente.post(f"/api/reuniones/{id_}/corregir", json={"buscar": "quartz", "por": 'cuarzo "Q"', "recordar": True})
    assert r.json() == {"cambios": 4}
    d = cliente.get(f"/api/reuniones/{id_}").json()
    assert d["segmentos"][1]["texto"].endswith("calacata cuarzo 'Q'.") and d["resumen"] == "Piso en cuarzo 'Q'."
    assert d["mapa"]["texto"] == "cuarzo 'Q'" and d["puntos"][0]["texto"] == "Piso en cuarzo 'Q'"
    assert len(cliente.get("/api/vocabulario").json()["reemplazos"]) == 2


def test_clientes_y_ficha(cliente):
    cid = cliente.post("/api/clientes", json={"nombre": "Naveen"}).json()["id"]
    assert cliente.post("/api/clientes", json={"nombre": " "}).status_code == 400
    id_ = reunion(cliente, titulo="Baño de visitas")
    assert cliente.patch(f"/api/reuniones/{id_}", json={"cliente_id": 99999}).status_code == 404
    assert cliente.patch(f"/api/reuniones/{id_}", json={"cliente_id": cid, "notas": " Ojo con la ventana ",
                                                        "marcas": [{"seg": 61, "nota": "precio"}, {"seg": 3}]}).status_code == 200
    procesar.resumir(id_)
    d = cliente.get(f"/api/reuniones/{id_}").json()
    assert d["cliente"] == "Naveen" and d["notas"] == "Ojo con la ventana"
    assert d["marcas"] == [{"seg": 3.0, "nota": ""}, {"seg": 61.0, "nota": "precio"}]
    assert "Ojo con la ventana" in procesar.apuntes(d) and "[01:01] precio" in procesar.apuntes(d)
    lista = cliente.get("/api/clientes").json()
    assert [(c["nombre"], c["reuniones"], c["pendientes"]) for c in lista] == [("Naveen", 1, 2)]
    ficha = cliente.get(f"/api/clientes/{cid}").json()
    assert len(ficha["reuniones"]) == 1 and len(ficha["pendientes"]) == 2 and len(ficha["decisiones"]) == 1
    assert len(cliente.get("/api/reuniones", params={"cliente": cid}).json()) == 1
    assert cliente.patch(f"/api/reuniones/{id_}", json={"cliente_id": 0}).status_code == 200
    assert cliente.get(f"/api/reuniones/{id_}").json()["cliente"] is None
    assert cliente.delete(f"/api/clientes/{cid}").status_code == 200
    assert cliente.get("/api/clientes").json() == []


def test_buscar_en_todo(cliente):
    id_ = reunion(cliente, titulo="Kamal")
    reunion(cliente, titulo="Otra")
    r = cliente.get("/api/buscar", params={"q": "MEDICION bano"}).json()
    assert len(r) == 2 and r[0]["coincidencias"][0]["inicio"] == 120.0 and r[0]["veces"] == 1
    r = cliente.get("/api/buscar", params={"q": "kamal"}).json()
    assert {x["id"]: x["en_titulo"] for x in r}[id_] is True
    assert cliente.get("/api/buscar", params={"q": "inexistente"}).json() == []
    assert cliente.get("/api/buscar", params={"q": " "}).json() == []


def test_mensaje_de_seguimiento_y_subida_con_marcas(cliente):
    id_ = reunion(cliente)
    assert cliente.post(f"/api/reuniones/{id_}/seguimiento", params={"idioma": "en"}).status_code == 201
    assert "EN INGLÉS" in db.preguntas(id_)[0]["pregunta"]
    r = cliente.post("/api/reuniones", files={"archivo": ("nota.m4a", b"audio", "audio/mp4")},
                     data={"titulo": "Nota", "marcas": json.dumps([{"seg": 12.34, "nota": "medida"}]), "notas": "Traer cinta"})
    d = db.obtener(r.json()["id"])
    assert d["marcas"] == [{"seg": 12.3, "nota": "medida"}] and d["notas"] == "Traer cinta"
    r = cliente.post("/api/reuniones", files={"archivo": ("otra.m4a", b"audio", "audio/mp4")}, data={"marcas": "no es json"})
    assert r.status_code == 201


def test_error_de_dll_se_explica_y_se_reintenta(cliente, monkeypatch):
    """Si a Windows le falta msvcp140.dll, Whisper no carga: el error se explica y al arrancar se vuelve a intentar."""
    id_ = db.crear(cliente.usuario_id, "subida", f"prueba:{os.urandom(6).hex()}", "dll", "2026-12-16T20:30:00+00:00",
                   130, None)
    db.actualizar(id_, archivo_audio="no-existe.m4a")

    def falla(*a, **k):
        raise FileNotFoundError("Could not find module 'C:\\x\\ctranslate2\\ctranslate2.dll' (or one of its dependencies).")

    monkeypatch.setattr(procesar, "transcribir", falla)
    procesar.procesar(next(f for f in db.pendientes() if f["id"] == id_))
    d = cliente.get(f"/api/reuniones/{id_}").json()
    assert d["estado"] == "error" and "Visual C++" in d["error"]
    assert id_ in [f["id"] for f in db.con_error_de_dll()]
