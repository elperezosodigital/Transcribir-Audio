"""Medición de velocidad del server con una base grande de mentira.

Correr:  python pruebas/rendimiento.py [--reuniones 300] [--frases 1500] [--json salida.json]

Arma una base temporal (no toca la real), levanta el server de verdad en un puerto libre y mide
cuánto tarda cada pedido que hace la app, uno por uno y con muchos teléfonos a la vez.
"""
import argparse
import json
import os
import random
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["DATOS"] = tempfile.mkdtemp(prefix="transcribir-rendimiento-")
os.environ["HABLANTES_ACTIVO"] = "no"
os.environ["PLAUD_ACTIVO"] = "no"

import httpx  # noqa: E402
import uvicorn  # noqa: E402

from servidor import app as servidor_app, db  # noqa: E402

PALABRAS = ("kitchen floor quartz cabinet bathroom tile shower budget quote tuesday measure wall paint light "
            "counter sink window door price deposit schedule permit plumbing electric drywall trim vanity "
            "backsplash island faucet grout hardwood laminate estimate invoice contract warranty delivery "
            "cocina baño piso medida presupuesto cliente visita azulejo pintura puerta ventana").split()


def frase(r: random.Random) -> str:
    return " ".join(r.choice(PALABRAS) for _ in range(r.randint(8, 18))).capitalize() + "."


def sembrar(reuniones: int, frases: int) -> tuple[str, list[int]]:
    r = random.Random(7)
    db.crear_usuario("medidor", "Medidor", "clave-larga-1")
    uid = db.usuario_por_nombre("medidor")["id"]
    clientes = [db.crear_cliente(uid, f"Cliente {i}") for i in range(10)]
    ids = []
    for n in range(reuniones):
        segmentos, t = [], 0.0
        for _ in range(frases):
            largo = r.uniform(2, 6)
            segmentos.append({"inicio": round(t, 2), "fin": round(t + largo, 2), "texto": frase(r), "hablante": r.randint(0, 2)})
            t += largo
        if n == reuniones // 2:  # una sola reunión dice esto: la búsqueda de algo raro
            segmentos[frases // 2]["texto"] = "We agreed on the zebrawood countertop for the Calacatta island."
        id_ = db.crear(uid, "subida", f"medir:{n}", f"Reunión {n}", f"2026-{1 + n % 12:02}-{1 + n % 28:02}T15:00:00+00:00",
                       int(t), None)
        db.actualizar(id_, segmentos=segmentos, estado="pendiente" if n < 5 else "listo", idioma="en",
                      resumen="## Resumen\n" + " ".join(frase(r) for _ in range(40)), cliente_id=clientes[n % 10],
                      hablantes={"0": "Hernán", "1": "Kamal"}, etiquetas=["cocina", "presupuesto"],
                      voces={str(h): [round(r.random(), 5) for _ in range(192)] for h in range(3)})
        for p in range(20):
            db.crear_punto(id_, uid, "tarea" if p % 2 else "decision", frase(r), "Hernán", inicio=float(p * 60))
        ids.append(id_)
    token, _ = db.iniciar_sesion("medidor", "clave-larga-1")
    return token, ids


def puerto_libre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def medir(c: httpx.Client, ruta: str, veces: int, cabeceras: dict | None = None) -> dict:
    tiempos, bytes_ = [], 0
    for _ in range(veces):
        inicio = time.perf_counter()
        with c.stream("GET", ruta, headers=cabeceras or {}) as resp:
            crudo = sum(len(t) for t in resp.iter_raw())  # lo que viaja por la red (comprimido si el server comprime)
        tiempos.append((time.perf_counter() - inicio) * 1000)
        assert resp.status_code in (200, 304), (ruta, resp.status_code)
        bytes_ = crudo
    return {"ms": round(statistics.median(tiempos), 2), "bytes": bytes_, "codigo": resp.status_code}


def telefonos(base: str, token: str, mezcla: list[str], total: int = 480) -> None:
    """16 teléfonos de mentira pidiendo cosas a la vez; imprime el resultado como JSON."""
    cab = {"Authorization": f"Bearer {token}"}
    local = threading.local()

    def uno_solo(i: int) -> tuple[str, float]:
        if not hasattr(local, "c"):
            local.c = httpx.Client(base_url=base, headers=cab, timeout=300)
        t = time.perf_counter()
        assert local.c.get(mezcla[i % len(mezcla)]).status_code == 200
        return mezcla[i % len(mezcla)], (time.perf_counter() - t) * 1000

    t = time.perf_counter()
    with ThreadPoolExecutor(16) as ex:
        crudos = list(ex.map(uno_solo, range(total)))
    duracion = time.perf_counter() - t
    tiempos = sorted(ms for _, ms in crudos)
    por_ruta: dict[str, list[float]] = {}
    for ruta, ms in crudos:
        por_ruta.setdefault(ruta, []).append(ms)
    print(json.dumps({"pedidos_por_segundo": round(total / duracion, 1), "ms_mediana": round(statistics.median(tiempos), 1),
                      "ms_p95": round(tiempos[int(total * 0.95)], 1),
                      "ms_mediana_por_pedido": {r: round(statistics.median(ms), 1) for r, ms in por_ruta.items()}}))


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] == "--telefonos":
        return telefonos(sys.argv[2], sys.argv[3], json.loads(sys.argv[4]))
    ap = argparse.ArgumentParser()
    ap.add_argument("--reuniones", type=int, default=300)
    ap.add_argument("--frases", type=int, default=1500)
    ap.add_argument("--json")
    a = ap.parse_args()

    inicio = time.time()
    token, ids = sembrar(a.reuniones, a.frases)
    print(f"Base de prueba: {a.reuniones} reuniones de {a.frases} frases ({time.time() - inicio:.0f} s en armarla)")
    puerto = puerto_libre()
    server = uvicorn.Server(uvicorn.Config(servidor_app.app, host="127.0.0.1", port=puerto, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    base = f"http://127.0.0.1:{puerto}"
    cab = {"Authorization": f"Bearer {token}"}
    c = httpx.Client(base_url=base, headers=cab, timeout=120)
    for _ in range(100):
        try:
            c.get("/api/ocupado")
            break
        except httpx.HTTPError:
            time.sleep(0.1)

    uno = ids[len(ids) // 3]
    pedidos = {
        "Estado del server (la app lo pide seguido)": ("/api/estado", 20),
        "Lista de reuniones": ("/api/reuniones", 20),
        "Lista filtrada por una palabra": ("/api/reuniones?buscar=zebrawood", 5),
        "Buscar en todo: palabra rara": ("/api/buscar?q=zebrawood", 5),
        "Buscar en todo: palabras comunes": ("/api/buscar?q=kitchen%20quartz", 5),
        "Abrir una reunión": (f"/api/reuniones/{uno}", 20),
        "Texto completo de una reunión": (f"/api/reuniones/{uno}/texto", 10),
        "Chat de una reunión": (f"/api/reuniones/{uno}/preguntas", 20),
        "Pendientes de todas las reuniones": ("/api/pendientes", 20),
        "Clientes": ("/api/clientes", 20),
        "Ficha de un cliente": ("/api/clientes/1", 10),
        "Versión del server": ("/api/version", 10),
    }
    resultados = {}
    for nombre, (ruta, veces) in pedidos.items():
        resultados[nombre] = medir(c, ruta, veces)
        print(f"{nombre:45} {resultados[nombre]['ms']:10.2f} ms {resultados[nombre]['bytes']:>10} bytes")

    # Volver a abrir una reunión que no cambió (lo que hace la app cada 15 s mientras el server trabaja)
    etag = c.get(f"/api/reuniones/{uno}").headers.get("etag")
    nombre = "Abrir de nuevo una reunión que no cambió"
    resultados[nombre] = medir(c, f"/api/reuniones/{uno}", 20, {"If-None-Match": etag} if etag else None)
    print(f"{nombre:45} {resultados[nombre]['ms']:10.2f} ms {resultados[nombre]['bytes']:>10} bytes")

    # Muchos teléfonos a la vez: 16 pidiendo cosas distintas sin parar. Los teléfonos de mentira corren en otro
    # proceso, para que no le quiten tiempo al server que se está midiendo.
    mezcla = ["/api/estado", "/api/reuniones", f"/api/reuniones/{uno}", "/api/pendientes", "/api/clientes",
              "/api/buscar?q=zebrawood"]
    salida = subprocess.run([sys.executable, __file__, "--telefonos", base, token, json.dumps(mezcla)],
                            capture_output=True, text=True, check=True).stdout
    resultados["16 teléfonos a la vez"] = json.loads(salida.strip().splitlines()[-1])
    print("16 teléfonos a la vez:", resultados["16 teléfonos a la vez"])
    if a.json:
        Path(a.json).write_text(json.dumps(resultados, ensure_ascii=False, indent=1), encoding="utf-8")
    server.should_exit = True


if __name__ == "__main__":
    main()
