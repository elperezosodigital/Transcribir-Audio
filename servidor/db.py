"""Base de datos SQLite: usuarios, sesiones y una fila por reunión."""
import hashlib
import json
import secrets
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
CREATE TABLE IF NOT EXISTS usuarios (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    usuario    TEXT NOT NULL UNIQUE COLLATE NOCASE,
    nombre     TEXT NOT NULL,
    hash       TEXT NOT NULL,
    es_admin   INTEGER NOT NULL DEFAULT 0,
    creado_en  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS preguntas (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    reunion_id  INTEGER NOT NULL REFERENCES reuniones(id) ON DELETE CASCADE,
    pregunta    TEXT NOT NULL,
    respuesta   TEXT,
    estado      TEXT NOT NULL DEFAULT 'pendiente',  -- pendiente | pensando | listo | error
    creada_en   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sesiones (
    token_hash TEXT PRIMARY KEY,
    usuario_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
    creada_en  TEXT NOT NULL
);
"""


def _ahora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def conectar() -> sqlite3.Connection:
    con = sqlite3.connect(config.BASE, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA foreign_keys=ON")
    con.executescript(ESQUEMA)
    columnas = {f["name"] for f in con.execute("PRAGMA table_info(reuniones)")}
    nuevas = {
        "usuario_id": "INTEGER REFERENCES usuarios(id)",  # bases creadas antes de que hubiera usuarios
        "hablantes": "TEXT",       # JSON: {"0": "Kamal", "1": "Hernán"} (nombres puestos a mano)
        "personas": "INTEGER",     # cuántas personas hablan, si el usuario lo dijo; si no, se adivina
        "plantilla": "TEXT",       # plantilla de resumen elegida (ver resumen.PLANTILLAS)
        "instrucciones": "TEXT",   # pedido propio para la plantilla "personalizada"
        "mapa": "TEXT",            # JSON del mapa mental: {"texto": ..., "hijos": [...]}
    }
    for nombre, tipo in nuevas.items():
        if nombre not in columnas:
            con.execute(f"ALTER TABLE reuniones ADD COLUMN {nombre} {tipo}")
    con.commit()
    return con


_con = conectar()


def existe(origen_id: str) -> bool:
    with _lock:
        return _con.execute("SELECT 1 FROM reuniones WHERE origen_id=?", (origen_id,)).fetchone() is not None


def crear(usuario_id: int, origen: str, origen_id: str, titulo: str, grabada_en: str | None,
          duracion_seg: int | None, archivo_audio: str | None, estado: str = "pendiente") -> int:
    ahora = _ahora()
    with _lock, _con:
        cur = _con.execute(
            "INSERT INTO reuniones (usuario_id, origen, origen_id, titulo, grabada_en, duracion_seg, archivo_audio,"
            " estado, creada_en, actualizada_en) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (usuario_id, origen, origen_id, titulo, grabada_en, duracion_seg, archivo_audio, estado, ahora, ahora),
        )
        return cur.lastrowid


def actualizar(id_: int, **campos) -> None:
    for clave in ("segmentos", "hablantes", "mapa"):
        if clave in campos and campos[clave] is not None and not isinstance(campos[clave], str):
            campos[clave] = json.dumps(campos[clave], ensure_ascii=False)
    campos["actualizada_en"] = _ahora()
    columnas = ", ".join(f"{k}=?" for k in campos)
    with _lock, _con:
        _con.execute(f"UPDATE reuniones SET {columnas} WHERE id=?", (*campos.values(), id_))


def pendientes(usuario_id: int | None = None) -> list[sqlite3.Row]:
    sql = "SELECT * FROM reuniones WHERE estado IN ('pendiente','descargando','transcribiendo','resumiendo')"
    args: list = []
    if usuario_id is not None:
        sql += " AND usuario_id=?"
        args.append(usuario_id)
    with _lock:
        return _con.execute(sql + " ORDER BY id", args).fetchall()


def listar(usuario_id: int, buscar: str | None = None, limite: int = 200) -> list[dict]:
    sql = ("SELECT id, origen, titulo, grabada_en, duracion_seg, estado, idioma, actualizada_en,"
           " substr(coalesce(resumen,''),1,400) AS vista_previa FROM reuniones")
    sql += " WHERE estado != 'borrada' AND usuario_id=?"
    args: list = [usuario_id]
    if buscar:
        sql += " AND (titulo LIKE ? OR segmentos LIKE ? OR resumen LIKE ?)"
        args += [f"%{buscar}%"] * 3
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
    datos["hablantes"] = json.loads(datos["hablantes"]) if datos.get("hablantes") else {}
    datos["mapa"] = json.loads(datos["mapa"]) if datos.get("mapa") else None
    return datos


def borrar(id_: int) -> dict | None:
    """Marca la reunión como borrada (no se elimina la fila para que Plaud no la vuelva a bajar)."""
    datos = obtener(id_)
    if datos:
        actualizar(id_, estado="borrada", segmentos="[]", resumen=None, mapa=None)
        with _lock, _con:
            _con.execute("DELETE FROM preguntas WHERE reunion_id=?", (id_,))
    return datos


# ---- Preguntas a una grabación ---------------------------------------------------------------

def crear_pregunta(reunion_id: int, pregunta: str) -> int:
    with _lock, _con:
        return _con.execute("INSERT INTO preguntas (reunion_id, pregunta, creada_en) VALUES (?,?,?)",
                            (reunion_id, pregunta, _ahora())).lastrowid


def preguntas(reunion_id: int) -> list[dict]:
    with _lock:
        return [dict(f) for f in _con.execute(
            "SELECT id, pregunta, respuesta, estado, creada_en FROM preguntas WHERE reunion_id=? ORDER BY id",
            (reunion_id,))]


def preguntas_pendientes() -> list[dict]:
    with _lock:
        return [dict(f) for f in _con.execute(
            "SELECT * FROM preguntas WHERE estado IN ('pendiente','pensando') ORDER BY id")]


def actualizar_pregunta(id_: int, **campos) -> None:
    columnas = ", ".join(f"{k}=?" for k in campos)
    with _lock, _con:
        _con.execute(f"UPDATE preguntas SET {columnas} WHERE id=?", (*campos.values(), id_))


def borrar_preguntas(reunion_id: int) -> None:
    with _lock, _con:
        _con.execute("DELETE FROM preguntas WHERE reunion_id=?", (reunion_id,))


# ---- Usuarios y sesiones ---------------------------------------------------------------------

ITERACIONES = 240_000


def _hash_contrasena(contrasena: str, sal: bytes | None = None) -> str:
    sal = sal or secrets.token_bytes(16)
    clave = hashlib.pbkdf2_hmac("sha256", contrasena.encode(), sal, ITERACIONES)
    return f"pbkdf2_sha256${ITERACIONES}${sal.hex()}${clave.hex()}"


def _verificar(contrasena: str, guardado: str) -> bool:
    try:
        _, iteraciones, sal, clave = guardado.split("$")
        calculada = hashlib.pbkdf2_hmac("sha256", contrasena.encode(), bytes.fromhex(sal), int(iteraciones))
        return secrets.compare_digest(calculada.hex(), clave)
    except ValueError:
        return False


def usuarios() -> list[dict]:
    with _lock:
        return [dict(f) for f in _con.execute("SELECT id, usuario, nombre, es_admin, creado_en FROM usuarios ORDER BY id")]


def usuario_por_nombre(usuario: str) -> dict | None:
    with _lock:
        f = _con.execute("SELECT * FROM usuarios WHERE usuario=?", (usuario,)).fetchone()
    return dict(f) if f else None


def crear_usuario(usuario: str, nombre: str, contrasena: str, es_admin: bool = False) -> int:
    with _lock, _con:
        primero = _con.execute("SELECT count(*) FROM usuarios").fetchone()[0] == 0
        cur = _con.execute(
            "INSERT INTO usuarios (usuario, nombre, hash, es_admin, creado_en) VALUES (?,?,?,?,?)",
            (usuario, nombre, _hash_contrasena(contrasena), int(es_admin or primero), _ahora()),
        )
        uid = cur.lastrowid
        if primero:
            # Las reuniones de antes de que hubiera usuarios pasan al primero (el administrador)
            _con.execute("UPDATE reuniones SET usuario_id=? WHERE usuario_id IS NULL", (uid,))
            _con.execute(
                "UPDATE reuniones SET origen_id='plaud:' || ? || ':' || substr(origen_id, 7)"
                " WHERE origen='plaud' AND origen_id NOT LIKE 'plaud:%:%'", (uid,)
            )
        return uid


def cambiar_contrasena(usuario_id: int, contrasena: str) -> None:
    with _lock, _con:
        _con.execute("UPDATE usuarios SET hash=? WHERE id=?", (_hash_contrasena(contrasena), usuario_id))
        _con.execute("DELETE FROM sesiones WHERE usuario_id=?", (usuario_id,))


def borrar_usuario(usuario_id: int) -> None:
    with _lock, _con:
        _con.execute("DELETE FROM sesiones WHERE usuario_id=?", (usuario_id,))
        _con.execute("UPDATE reuniones SET estado='borrada' WHERE usuario_id=?", (usuario_id,))
        _con.execute("DELETE FROM usuarios WHERE id=?", (usuario_id,))


def iniciar_sesion(usuario: str, contrasena: str) -> tuple[str, dict] | None:
    u = usuario_por_nombre(usuario)
    if not u or not _verificar(contrasena, u["hash"]):
        return None
    token = secrets.token_urlsafe(32)
    with _lock, _con:
        _con.execute("INSERT INTO sesiones (token_hash, usuario_id, creada_en) VALUES (?,?,?)",
                     (hashlib.sha256(token.encode()).hexdigest(), u["id"], _ahora()))
    return token, u


def usuario_por_token(token: str) -> dict | None:
    with _lock:
        f = _con.execute(
            "SELECT u.id, u.usuario, u.nombre, u.es_admin FROM sesiones s JOIN usuarios u ON u.id = s.usuario_id"
            " WHERE s.token_hash=?", (hashlib.sha256(token.encode()).hexdigest(),)
        ).fetchone()
    return dict(f) if f else None


def cerrar_sesion(token: str) -> None:
    with _lock, _con:
        _con.execute("DELETE FROM sesiones WHERE token_hash=?", (hashlib.sha256(token.encode()).hexdigest(),))
