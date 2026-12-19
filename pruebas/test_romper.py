"""30 maneras de romper el server (y una más que apareció arreglando). Cada prueba es un ataque o un descuido
posible y dice qué tiene que pasar.

Correr:  python -m pytest pruebas/test_romper.py -v
"""
import json
import os
import socket
import statistics
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor

os.environ.setdefault("DATOS", tempfile.mkdtemp(prefix="transcribir-pruebas-"))
os.environ["HABLANTES_ACTIVO"] = "no"
os.environ["PLAUD_ACTIVO"] = "no"

import httpx  # noqa: E402
import pytest  # noqa: E402
import uvicorn  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from servidor import app as servidor_app, config, db, procesar, resumen  # noqa: E402

SEGMENTOS = [
    {"inicio": 0.0, "fin": 4.0, "texto": "Hi Kamal, thanks for having me.", "hablante": 0},
    {"inicio": 4.0, "fin": 9.0, "texto": "We want the kitchen floor in calacata quartz.", "hablante": 1},
]
MAPA = {"texto": "Cocina", "hijos": [{"texto": "Piso de Persona 1", "hijos": []}]}
JSON_ = {"Content-Type": "application/json"}


def _cliente(nombre: str, admin: bool = False) -> TestClient:
    db.crear_usuario(nombre, "Prueba", "clave-larga-1", es_admin=admin)
    token, _ = db.iniciar_sesion(nombre, "clave-larga-1")
    c = TestClient(servidor_app.app, raise_server_exceptions=False)
    c.headers["Authorization"] = f"Bearer {token}"
    c.usuario = db.usuario_por_nombre(nombre)
    return c


@pytest.fixture()
def c(monkeypatch):
    monkeypatch.setattr(resumen, "disponible", lambda: True)
    monkeypatch.setattr(procesar, "avisar_trabajo_nuevo", lambda: None)
    monkeypatch.setattr(procesar, "avisar_pregunta", lambda: None)
    if hasattr(servidor_app, "_intentos"):
        servidor_app._intentos.clear()
    return _cliente(f"r{os.urandom(4).hex()}")


def reunion(c, **campos) -> int:
    id_ = db.crear(c.usuario["id"], "subida", f"prueba:{os.urandom(6).hex()}", "Cocina Kamal", "2026-12-16T20:30:00+00:00", 130, None)
    db.actualizar(id_, **{"segmentos": SEGMENTOS, "estado": "listo", **campos})
    return id_


def subir(c, contenido=b"audio de mentira", nombre="nota.m4a", **datos):
    return c.post("/api/reuniones", files={"archivo": (nombre, contenido, "audio/mp4")}, data=datos)


def abre(c, id_: int) -> dict:
    """La reunión se tiene que poder abrir (si esto da 500, en la app queda inservible)."""
    r = c.get(f"/api/reuniones/{id_}")
    assert r.status_code == 200, r.text
    return r.json()


# ---- Subir audios ----------------------------------------------------------------------------

def test_01_dos_subidas_en_el_mismo_segundo(c, monkeypatch):
    """Dos audios con el mismo nombre que llegan en el mismo segundo (la cola sin conexión manda varios seguidos)."""
    monkeypatch.setattr(servidor_app.time, "time", lambda: 1_800_000_000.0)
    a, b = subir(c, b"primero"), subir(c, b"segundo")
    assert a.status_code == 201 and b.status_code == 201
    rutas = [db.obtener(r.json()["id"])["archivo_audio"] for r in (a, b)]
    assert rutas[0] != rutas[1]
    assert [open(r, "rb").read() for r in rutas] == [b"primero", b"segundo"]


def test_02_marcas_sin_el_segundo(c):
    """Una marca mal armada no tiene que impedir que suba la grabación."""
    assert subir(c, marcas='[{"nota": "sin segundo"}]').status_code == 201
    assert subir(c, marcas='[1, "x", null]').status_code == 201


def test_03_marca_en_el_minuto_infinito_al_subir(c):
    r = subir(c, marcas='[{"seg": 1e999, "nota": "x"}, {"seg": 12, "nota": "buena"}]')
    assert r.status_code == 201
    assert [m["seg"] for m in abre(c, r.json()["id"])["marcas"]] == [12.0]


def test_04_marca_en_el_minuto_infinito_al_editar(c):
    id_ = reunion(c)
    r = c.patch(f"/api/reuniones/{id_}", content=b'{"marcas": [{"seg": 1e999, "nota": ""}]}', headers=JSON_)
    assert r.status_code in (200, 400, 422)
    abre(c, id_)


def test_05_punto_en_el_minuto_infinito(c):
    id_ = reunion(c)
    r = c.post(f"/api/reuniones/{id_}/puntos/nuevo", content=b'{"texto": "Medir", "inicio": 1e999}', headers=JSON_)
    assert r.status_code in (201, 400, 422)
    abre(c, id_)
    assert c.get("/api/pendientes").status_code == 200


def test_06_foto_en_el_minuto_infinito(c):
    id_ = reunion(c)
    for seg in ("inf", "nan", "-inf"):
        r = c.post(f"/api/reuniones/{id_}/fotos", files={"archivo": ("f.jpg", b"\xff\xd8", "image/jpeg")}, data={"seg": seg})
        assert r.status_code in (201, 400, 422)
    abre(c, id_)


def test_07_hablante_con_un_numero_raro(c):
    id_ = reunion(c)
    for clave in ("²", "٣", "9" * 5000):
        r = c.patch(f"/api/reuniones/{id_}", json={"hablantes": {clave: "Kamal"}})
        assert r.status_code == 400, (clave[:5], r.status_code)


def test_08_fecha_que_no_existe(c):
    id_ = reunion(c)
    assert c.post(f"/api/reuniones/{id_}/puntos/nuevo", json={"texto": "x", "fecha": "2026-99-99"}).status_code == 400
    assert c.post(f"/api/reuniones/{id_}/puntos/nuevo", json={"texto": "x", "fecha": "2026-02-30"}).status_code == 400
    assert c.post(f"/api/reuniones/{id_}/puntos/nuevo", json={"texto": "x", "fecha": "2026-12-24"}).status_code == 201


def test_09_numero_de_reunion_gigante(c):
    """Un id que no entra en la base tiene que dar "no existe", no un error del server."""
    gigante = "9" * 30
    assert c.get(f"/api/reuniones/{gigante}").status_code in (404, 422)
    assert c.get(f"/api/reuniones?cliente={gigante}").status_code in (200, 404, 422)
    assert c.delete(f"/api/puntos/{gigante}").status_code in (404, 422)
    assert c.get(f"/api/fotos/{gigante}").status_code in (404, 422)


def test_10_el_mismo_audio_pedido_ocho_veces_a_la_vez(c):
    """El audio se convierte para el iPhone la primera vez que se pide: si llegan varios pedidos juntos
    (la app reintenta, o dos teléfonos), ninguno tiene que fallar ni recibir un archivo a medias."""
    origen = config.AUDIOS / f"plaud_{os.urandom(4).hex()}.audio"
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=60",
                    "-c:a", "libopus", "-f", "ogg", str(origen)], check=True)
    id_ = reunion(c, archivo_audio=str(origen))
    with ThreadPoolExecutor(8) as ex:
        respuestas = list(ex.map(lambda _: c.get(f"/api/reuniones/{id_}/audio"), range(8)))
    assert [r.status_code for r in respuestas] == [200] * 8
    assert len({len(r.content) for r in respuestas}) == 1 and len(respuestas[0].content) > 10_000
    assert not list(config.AUDIOS.glob(f"{origen.name}*tmp*"))  # sin restos de conversiones a medias


def test_11_subida_demasiado_grande(c, monkeypatch):
    """Un archivo enorme no tiene que llenar el disco del server."""
    monkeypatch.setattr(config, "MAX_SUBIDA_MB", 1, raising=False)
    antes = set(config.AUDIOS.iterdir())
    assert subir(c, b"x" * (2 << 20)).status_code == 413
    assert set(config.AUDIOS.iterdir()) == antes  # y no queda el pedazo guardado
    assert subir(c, b"x" * 1000).status_code == 201


def test_12_subida_vacia(c):
    antes = set(config.AUDIOS.iterdir())
    assert subir(c, b"").status_code == 400
    assert set(config.AUDIOS.iterdir()) == antes


def test_13_pedido_gigante_sin_iniciar_sesion(c):
    """Cualquiera que llegue al server puede mandar esto sin contraseña: no tiene que tragarse 20 MB."""
    r = TestClient(servidor_app.app).post("/api/login", json={"usuario": "x", "contrasena": "a" * (20 << 20)})
    assert r.status_code == 413


def test_14_audio_que_no_es_audio(c):
    """Un archivo cualquiera con nombre .mp3: la reunión queda en error con el motivo, y el server sigue."""
    id_ = subir(c, os.urandom(4000), nombre="basura.mp3").json()["id"]
    fila = next(f for f in db.pendientes(c.usuario["id"]) if f["id"] == id_)
    procesar.procesar(fila)
    d = abre(c, id_)
    assert d["estado"] == "error" and "ffmpeg" in d["error"]
    assert procesar.estado["trabajando_en"] is None


def test_15_nombre_de_archivo_tramposo(c):
    """Un nombre con ../ no tiene que escribir fuera de la carpeta de audios."""
    id_ = subir(c, nombre="../../../../tmp/fuera.mp3").json()["id"]
    from pathlib import Path
    assert Path(db.obtener(id_)["archivo_audio"]).resolve().parent == config.AUDIOS.resolve()
    reunion_ = reunion(c)
    r = c.post(f"/api/reuniones/{reunion_}/fotos", files={"archivo": ("../../fuera.jpg", b"\xff\xd8", "image/jpeg")})
    assert r.status_code == 201
    assert all(Path(config.FOTOS / a).resolve().parent == config.FOTOS.resolve() for a in db.archivos_de_fotos(reunion_))


# ---- Borrar y volver a procesar --------------------------------------------------------------

def test_16_borrar_una_reunion_borra_tambien_su_audio(c):
    """Al borrar una reunión no tiene que quedar el audio en el disco (ni el de Plaud ni la copia para el iPhone)."""
    for origen in ("plaud", "subida"):
        audio = config.AUDIOS / f"{origen}_{os.urandom(4).hex()}.audio"
        copia = audio.with_name(audio.name + ".m4a")
        audio.write_bytes(b"audio")
        copia.write_bytes(b"copia")
        id_ = db.crear(c.usuario["id"], origen, f"{origen}:{os.urandom(4).hex()}", "Para borrar", None, 10, str(audio))
        assert c.delete(f"/api/reuniones/{id_}").status_code == 200
        assert not audio.exists() and not copia.exists(), origen


def test_17_volver_a_transcribir_sin_audio(c):
    """Si el audio ya se borró, pedir "volver a transcribir" no tiene que dejar la reunión en error."""
    id_ = reunion(c, resumen="## Resumen\nTodo bien.")
    assert c.post(f"/api/reuniones/{id_}/reprocesar").status_code == 409
    assert abre(c, id_)["estado"] == "listo"


def test_18_fotos_en_el_mismo_milisegundo(c, monkeypatch):
    monkeypatch.setattr(servidor_app.time, "time", lambda: 1_800_000_000.0)
    id_ = reunion(c)
    ids = [c.post(f"/api/reuniones/{id_}/fotos", files={"archivo": ("f.jpg", contenido, "image/jpeg")}).json()["id"]
           for contenido in (b"\xff\xd8uno", b"\xff\xd8dos")]
    assert [c.get(f"/api/fotos/{i}").content for i in ids] == [b"\xff\xd8uno", b"\xff\xd8dos"]


# ---- Corregir palabras y nombres -------------------------------------------------------------

def test_19_corregir_una_palabra_no_rompe_el_mapa(c):
    """Corregir la palabra "texto" o "hijos" no tiene que romper el mapa mental (por dentro usa esas palabras)."""
    id_ = reunion(c, mapa=MAPA, resumen="El texto del contrato y los hijos de Kamal.")
    for palabra in ("texto", "hijos"):
        assert c.post(f"/api/reuniones/{id_}/corregir", json={"buscar": palabra, "por": "palabra"}).status_code == 200
    d = abre(c, id_)
    assert d["mapa"] == MAPA
    assert d["resumen"] == "El palabra del contrato y los palabra de Kamal."


def test_20_un_nombre_de_persona_no_rompe_el_mapa(c):
    id_ = reunion(c, mapa=MAPA)
    for nombre in ("hijos", "Ana"):
        assert c.patch(f"/api/reuniones/{id_}", json={"hablantes": {"0": nombre}}).status_code == 200
    assert abre(c, id_)["mapa"] == {"texto": "Cocina", "hijos": [{"texto": "Piso de Ana", "hijos": []}]}


def test_21_buscar_simbolos_no_devuelve_todo(c):
    """Buscar % o _ tiene que buscar ese símbolo, no devolver todas las reuniones."""
    reunion(c)
    con_simbolo = reunion(c, titulo="Descuento del 15% en pisos")
    assert [r["id"] for r in c.get("/api/reuniones", params={"buscar": "%"}).json()] == [con_simbolo]
    assert c.get("/api/reuniones", params={"buscar": "_"}).json() == []


def test_22_exportar_con_letras_raras(c):
    """Emojis, chino y caracteres de control en las notas no tienen que impedir exportar."""
    raro = "Baño 🏠 de 王先生 \x00\x0b\x1f “listo” — 15 m²"
    id_ = reunion(c, titulo=raro, resumen=f"## Resumen\n{raro}\n\n- **{raro}**", notas=raro,
                  segmentos=[{"inicio": 0.0, "fin": 2.0, "texto": raro, "hablante": 0}])
    for formato in ("pdf", "docx", "md", "txt"):
        r = c.get(f"/api/reuniones/{id_}/exportar", params={"formato": formato})
        assert r.status_code == 200 and len(r.content) > 50, formato
    assert c.get(f"/api/reuniones/{id_}/srt").status_code == 200


def test_23_una_fila_rota_no_tumba_la_busqueda(c):
    """Si una reunión quedó mal guardada (corte de luz a mitad de escritura), las demás se tienen que poder buscar y ver."""
    buena = reunion(c)
    rota = reunion(c)
    with db._lock, db._con:
        db._con.execute("UPDATE reuniones SET segmentos='[{\"inicio\": 0, ', mapa='{', etiquetas='[' WHERE id=?", (rota,))
    assert [r["id"] for r in c.get("/api/buscar", params={"q": "calacata"}).json()] == [buena]
    assert {r["id"] for r in c.get("/api/reuniones").json()} >= {buena, rota}
    assert c.get(f"/api/reuniones/{rota}").status_code == 200  # se abre, aunque sin texto


# ---- Sesiones, contraseñas y otros usuarios --------------------------------------------------

def test_24_probar_contrasenas_a_lo_loco(c):
    """Después de varios intentos fallidos el server deja de probar (y de gastar procesador) por un rato."""
    nombre = c.usuario["usuario"]
    anonimo = TestClient(servidor_app.app)
    inicio = time.time()
    codigos = [anonimo.post("/api/login", json={"usuario": nombre, "contrasena": f"mala-{i}"}).status_code for i in range(25)]
    assert 429 in codigos and set(codigos) <= {401, 429}
    assert time.time() - inicio < 15
    # a otro usuario no lo afecta
    otro = _cliente(f"o{os.urandom(4).hex()}")
    assert anonimo.post("/api/login", json={"usuario": otro.usuario["usuario"], "contrasena": "clave-larga-1"}).status_code == 200


def test_25_un_ataque_al_login_no_frena_a_los_demas(c):
    """60 intentos de contraseña a la vez no tienen que dejar esperando a quien ya está usando la app."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        puerto = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(servidor_app.app, host="127.0.0.1", port=puerto, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    base = f"http://127.0.0.1:{puerto}"
    for _ in range(100):
        try:
            httpx.get(f"{base}/api/ocupado")
            break
        except httpx.HTTPError:
            time.sleep(0.05)
    try:
        def atacar(i):
            return httpx.post(f"{base}/api/login", json={"usuario": f"nadie{i % 3}", "contrasena": "x"}, timeout=60).status_code

        with ThreadPoolExecutor(60) as ex:
            ataques = [ex.submit(atacar, i) for i in range(120)]
            time.sleep(0.3)
            tiempos = []
            for _ in range(10):
                t = time.perf_counter()
                assert httpx.get(f"{base}/api/estado", headers={"Authorization": c.headers["Authorization"]}, timeout=60).status_code == 200
                tiempos.append(time.perf_counter() - t)
            assert {a.result() for a in ataques} <= {401, 429}
        assert statistics.median(tiempos) < 0.3, tiempos
    finally:
        server.should_exit = True


def test_26_dos_altas_del_mismo_usuario_a_la_vez(c, monkeypatch):
    admin = _cliente(f"a{os.urandom(4).hex()}", admin=True)
    nuevo = {"usuario": f"n{os.urandom(4).hex()}", "contrasena": "clave-larga-2"}
    assert admin.post("/api/usuarios", json=nuevo).status_code == 201
    monkeypatch.setattr(db, "usuario_por_nombre", lambda _: None)  # el segundo pedido llegó antes de que se guardara el primero
    assert admin.post("/api/usuarios", json=nuevo).status_code == 400


def test_27_otro_usuario_no_ve_ni_toca_nada(c):
    otro = _cliente(f"o{os.urandom(4).hex()}")
    id_ = reunion(c, mapa=MAPA, resumen="Secreto")
    punto = c.post(f"/api/reuniones/{id_}/puntos/nuevo", json={"texto": "Tarea privada"}).json()["id"]
    foto = c.post(f"/api/reuniones/{id_}/fotos", files={"archivo": ("f.jpg", b"\xff\xd8", "image/jpeg")}).json()["id"]
    cliente_id = c.post("/api/clientes", json={"nombre": "Kamal"}).json()["id"]
    intentos = [
        otro.get(f"/api/reuniones/{id_}"), otro.get(f"/api/reuniones/{id_}/texto"), otro.get(f"/api/reuniones/{id_}/srt"),
        otro.get(f"/api/reuniones/{id_}/exportar"), otro.get(f"/api/reuniones/{id_}/audio"),
        otro.get(f"/api/reuniones/{id_}/preguntas"), otro.post(f"/api/reuniones/{id_}/preguntas", json={"pregunta": "?"}),
        otro.patch(f"/api/reuniones/{id_}", json={"titulo": "mío"}), otro.delete(f"/api/reuniones/{id_}"),
        otro.post(f"/api/reuniones/{id_}/reprocesar"), otro.post(f"/api/reuniones/{id_}/corregir", json={"buscar": "a", "por": "b"}),
        otro.post(f"/api/reuniones/{id_}/puntos/nuevo", json={"texto": "x"}), otro.post(f"/api/reuniones/{id_}/seguimiento"),
        otro.post(f"/api/reuniones/{id_}/fotos", files={"archivo": ("f.jpg", b"x", "image/jpeg")}),
        otro.delete(f"/api/reuniones/{id_}/audio"), otro.post("/api/reuniones/unir", json={"ids": [id_, id_ + 1]}),
        otro.patch(f"/api/puntos/{punto}", json={"hecho": True}), otro.delete(f"/api/puntos/{punto}"),
        otro.get(f"/api/fotos/{foto}"), otro.delete(f"/api/fotos/{foto}"),
        otro.get(f"/api/clientes/{cliente_id}"), otro.patch(f"/api/clientes/{cliente_id}", json={"nombre": "x"}),
        otro.delete(f"/api/clientes/{cliente_id}"),
    ]
    assert [r.status_code for r in intentos] == [404] * len(intentos)
    assert otro.get("/api/reuniones").json() == [] and otro.get("/api/pendientes").json() == []
    assert otro.get("/api/buscar", params={"q": "calacata"}).json() == [] and otro.get("/api/usuarios").status_code == 403
    assert abre(c, id_)["titulo"] == "Cocina Kamal" and len(abre(c, id_)["puntos"]) == 1


def test_28_la_sesion_vieja_muere_al_cambiar_la_contrasena(c):
    assert c.post("/api/contrasena", json={"actual": "clave-larga-1", "nueva": "clave-nueva-22"}).status_code == 200
    assert c.get("/api/reuniones").status_code == 401
    assert TestClient(servidor_app.app).get("/api/reuniones", headers={"Authorization": "Bearer " + "x" * 5000}).status_code == 401


# ---- Aguante ---------------------------------------------------------------------------------

def test_29_el_ciclo_de_trabajo_sobrevive_a_un_error(c, monkeypatch):
    """Si una revisión falla por algo inesperado, el server tiene que seguir transcribiendo en la siguiente vuelta.
    Antes el hilo se moría callado y no se transcribía nada más hasta reiniciar."""
    vueltas = {"n": 0}

    class Reloj:
        def wait(self, _):
            vueltas["n"] += 1
            time.sleep(0.02 if vueltas["n"] < 5 else 3600)

        def clear(self):
            pass

    reales = db.usuarios
    fallas = {"n": 0}

    def usuarios_que_falla():
        fallas["n"] += 1
        if fallas["n"] == 2:  # la primera revisión se rompe
            raise RuntimeError("disco lleno")
        return reales()

    monkeypatch.setattr(procesar, "_despertar", Reloj())
    monkeypatch.setattr(procesar, "_hay_preguntas", Reloj())
    monkeypatch.setattr(db, "usuarios", usuarios_que_falla)
    monkeypatch.setattr(db, "pendientes", lambda *a: [])
    monkeypatch.setattr(db, "con_error_de_dll", lambda: [])
    monkeypatch.setattr(db, "pendientes_de_puntos", lambda: [])
    monkeypatch.setattr(procesar, "buscar_en_carpeta", lambda u: None)
    hilo = threading.Thread(target=procesar.ciclo, daemon=True)
    hilo.start()
    time.sleep(0.5)
    assert hilo.is_alive() and vueltas["n"] >= 3

    # lo mismo con el hilo que responde preguntas
    monkeypatch.setattr(db, "preguntas_generales_pendientes", lambda: [])
    cuenta = {"n": 0}

    def preguntas_que_fallan():
        cuenta["n"] += 1
        if cuenta["n"] == 2:
            raise RuntimeError("base ocupada")
        return []

    monkeypatch.setattr(db, "preguntas_pendientes", preguntas_que_fallan)
    vueltas["n"] = 0
    hilo2 = threading.Thread(target=procesar.ciclo_preguntas, daemon=True)
    hilo2.start()
    time.sleep(0.5)
    assert hilo2.is_alive() and cuenta["n"] >= 3


def test_30_veinticuatro_telefonos_escribiendo_y_leyendo_a_la_vez(c):
    """Estrés: 24 hilos mezclando lecturas y escrituras sobre las mismas reuniones. Nada de errores ni datos perdidos."""
    ids = [reunion(c, mapa=MAPA, resumen="## Resumen\nHablaron de la cocina.") for _ in range(6)]
    token = c.headers["Authorization"]

    def telefono(n: int) -> list[int]:
        cc = TestClient(servidor_app.app, raise_server_exceptions=False)
        cc.headers["Authorization"] = token
        codigos = []
        for i in range(25):
            id_ = ids[(n + i) % len(ids)]
            codigos += [
                cc.get("/api/reuniones").status_code,
                cc.get(f"/api/reuniones/{id_}").status_code,
                cc.post(f"/api/reuniones/{id_}/puntos/nuevo", json={"texto": f"tarea {n}-{i}"}).status_code,
                cc.patch(f"/api/reuniones/{id_}", json={"notas": f"nota {n}-{i}", "etiquetas": [f"e{n}"]}).status_code,
                cc.get("/api/buscar", params={"q": "kitchen"}).status_code,
                cc.get("/api/pendientes").status_code,
                cc.get("/api/estado").status_code,
            ]
        return codigos

    with ThreadPoolExecutor(24) as ex:
        codigos = [x for lista in ex.map(telefono, range(24)) for x in lista]
    assert set(codigos) == {200, 201}, {x: codigos.count(x) for x in set(codigos)}
    assert sum(len(db.puntos(i)) for i in ids) == 24 * 25  # ninguna tarea se perdió
    assert all(json.dumps(abre(c, i)) for i in ids)


def test_31_escuchar_un_audio_de_la_carpeta_no_lo_duplica(c, monkeypatch):
    """Extra. Al escuchar en el iPhone un audio que dejaste en tu carpeta del celular, el server guardaba la copia
    convertida en esa misma carpeta, y en la revisión siguiente la tomaba como una grabación nueva."""
    carpeta = procesar.carpeta_de(c.usuario["usuario"])
    origen = carpeta / "visita.ogg"
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
                    "-c:a", "libopus", str(origen)], check=True)
    id_ = db.crear(c.usuario["id"], "celular", f"archivo:{origen}", "visita", None, 3, str(origen))
    db.actualizar(id_, segmentos=SEGMENTOS, estado="listo")
    assert c.get(f"/api/reuniones/{id_}/audio").status_code == 200
    monkeypatch.setattr(procesar.time, "sleep", lambda _: None)
    procesar.buscar_en_carpeta(c.usuario)
    assert [r["id"] for r in c.get("/api/reuniones").json()] == [id_]
    assert sorted(p.name for p in carpeta.iterdir()) == ["visita.ogg"]
