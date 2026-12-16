"""Base de datos SQLite con una fila por reunión."""
import json
import sqlite3
import threading
from datetime import datetime, timezone

from . import config

_lock = threading.Lock()

ESQUEMA = """
CREATE TABLE IF NOT EXISTS reuniones (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    origen        TEXT NOT NULL,              -- plaud | celular | subida
    origen_id     TEXT NOT NULL UNIQUE,       -- id de Plaud o ruta/nombre del archivo
    titulo        TEXT NOT NULL,
    grabada_en    TEXT,                       -- ISO 8601
    duracion_seg  INTEGER,
    archivo_audio TEXT,
    estado        TEXT NOT NULL DEFAULT 'pendiente',  -- pendiente | descargando | transcribiendo | resumiendo | listo | error | borrada
    error         TEXT,
    idioma        TEXT,
    segmentos     TEXT,                       -- JSON: [{"inicio": s, "fin": s, "texto": "..."}]
    resumen       TEXT,                       -- Markdown
    creada_en     TEXT NOT NULL,
    actualizada_en TEXT NOT NULL
);
"""


def _ahora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def conectar() -> sqlite3.Connection:
    con = sqlite3.connect(config.BASE, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(ESQUEMA)
    return con


_con = conectar()


def existe(origen_id: str) -> bool:
    with _lock:
        return _con.execute("SELECT 1 FROM reuniones WHERE origen_id=?", (origen_id,)).fetchone() is not None


def crear(origen: str, origen_id: str, titulo: str, grabada_en: str | None, duracion_seg: int | None,
          archivo_audio: str | None, estado: str = "pendiente") -> int:
    ahora = _ahora()
    with _lock, _con:
        cur = _con.execute(
            "INSERT INTO reuniones (origen, origen_id, titulo, grabada_en, duracion_seg, archivo_audio, estado,"
            " creada_en, actualizada_en) VALUES (?,?,?,?,?,?,?,?,?)",
            (origen, origen_id, titulo, grabada_en, duracion_seg, archivo_audio, estado, ahora, ahora),
        )
        return cur.lastrowid


def actualizar(id_: int, **campos) -> None:
    if "segmentos" in campos and not isinstance(campos["segmentos"], str):
        campos["segmentos"] = json.dumps(campos["segmentos"], ensure_ascii=False)
    campos["actualizada_en"] = _ahora()
    columnas = ", ".join(f"{k}=?" for k in campos)
    with _lock, _con:
        _con.execute(f"UPDATE reuniones SET {columnas} WHERE id=?", (*campos.values(), id_))


def pendientes() -> list[sqlite3.Row]:
    with _lock:
        return _con.execute(
            "SELECT * FROM reuniones WHERE estado IN ('pendiente','descargando','transcribiendo','resumiendo') ORDER BY id"
        ).fetchall()


def listar(buscar: str | None = None, limite: int = 200) -> list[dict]:
    sql = ("SELECT id, origen, titulo, grabada_en, duracion_seg, estado, idioma, actualizada_en,"
           " substr(coalesce(resumen,''),1,400) AS vista_previa FROM reuniones")
    sql += " WHERE estado != 'borrada'"
    args: list = []
    if buscar:
        sql += " AND (titulo LIKE ? OR segmentos LIKE ? OR resumen LIKE ?)"
        args = [f"%{buscar}%"] * 3
    sql += " ORDER BY coalesce(grabada_en, creada_en) DESC LIMIT ?"
    args.append(limite)
    with _lock:
        return [dict(r) for r in _con.execute(sql, args).fetchall()]


def obtener(id_: int) -> dict | None:
    with _lock:
        fila = _con.execute("SELECT * FROM reuniones WHERE id=?", (id_,)).fetchone()
    if not fila:
        return None
    datos = dict(fila)
    datos["segmentos"] = json.loads(datos["segmentos"]) if datos["segmentos"] else []
    return datos


def borrar(id_: int) -> dict | None:
    """Marca la reunión como borrada (no se elimina la fila para que Plaud no la vuelva a bajar)."""
    datos = obtener(id_)
    if datos:
        actualizar(id_, estado="borrada", segmentos="[]", resumen=None)
    return datos
