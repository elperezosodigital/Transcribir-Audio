"""Base de datos SQLite: usuarios, sesiones y una fila por reunión."""
import hashlib
import json
import secrets
import sqlite3
import threading
from datetime import datetime, timezone

from . import config

_lock = threading.Lock()
JSON_EXTRA = {"marcas": [], "capitulos": [], "datos": {}, "etiquetas": [], "voces": {}}  # columnas JSON y su valor vacío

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
CREATE TABLE IF NOT EXISTS puntos (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    reunion_id  INTEGER NOT NULL REFERENCES reuniones(id) ON DELETE CASCADE,
    usuario_id  INTEGER NOT NULL,
    tipo        TEXT NOT NULL,              -- tarea | decision | pregunta | fecha
    texto       TEXT NOT NULL,
    quien       TEXT,                       -- a quién le toca (tareas)
    cuando      TEXT,                       -- la fecha tal como se dijo ("el martes que viene")
    fecha       TEXT,                       -- AAAA-MM-DD si se pudo calcular
    hora        TEXT,                       -- HH:MM si se dijo
    inicio      REAL,                       -- segundo de la grabación de donde sale
    hecho       INTEGER NOT NULL DEFAULT 0,
    manual      INTEGER NOT NULL DEFAULT 0, -- 1 = lo escribió el usuario (no se pisa al volver a extraer)
    creada_en   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS puntos_reunion ON puntos(reunion_id);
CREATE TABLE IF NOT EXISTS clientes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    usuario_id  INTEGER NOT NULL,
    nombre      TEXT NOT NULL,
    notas       TEXT,
    idioma      TEXT,                       -- es | en | vacío = detectar solo
    palabras    TEXT,                       -- nombres y términos propios de este cliente, uno por línea
    creado_en   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS vocabulario (
    usuario_id  INTEGER PRIMARY KEY,
    palabras    TEXT NOT NULL DEFAULT '',   -- nombres, marcas y términos, uno por línea
    reemplazos  TEXT NOT NULL DEFAULT '[]'  -- JSON: [{"de": "cuarzo calacata", "a": "cuarzo Calacatta"}]
);
CREATE TABLE IF NOT EXISTS fotos (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    reunion_id  INTEGER NOT NULL REFERENCES reuniones(id) ON DELETE CASCADE,
    usuario_id  INTEGER NOT NULL,
    seg         REAL,                       -- segundo de la grabación en que se sacó (si fue grabando)
    nota        TEXT,
    archivo     TEXT NOT NULL,              -- nombre del archivo en datos/fotos
    creada_en   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS voces (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    usuario_id  INTEGER NOT NULL,
    nombre      TEXT NOT NULL,
    vector      TEXT NOT NULL,              -- JSON: huella de voz promedio
    muestras    INTEGER NOT NULL DEFAULT 1,
    UNIQUE (usuario_id, nombre)
);
CREATE TABLE IF NOT EXISTS preguntas_generales (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    usuario_id  INTEGER NOT NULL,
    pregunta    TEXT NOT NULL,
    respuesta   TEXT,
    fuentes     TEXT,                       -- JSON: [{"id": 3, "titulo": "...", "inicio": 125.0}]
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
        "cliente_id": "INTEGER",   # cliente (carpeta) al que pertenece
        "marcas": "TEXT",          # JSON: [{"seg": 125.0, "nota": "medida de la cocina"}] momentos marcados
        "notas": "TEXT",           # notas escritas a mano por el usuario
        "capitulos": "TEXT",       # JSON: [{"inicio": 0.0, "titulo": "Cocina"}]
        "datos": "TEXT",           # JSON con los datos de la obra (dirección, materiales, medidas...)
        "etiquetas": "TEXT",       # JSON: ["cocina", "presupuesto"]
        "puntos_estado": "TEXT",   # NULL = nunca se sacaron | pendiente | listo | error
        "voces": "TEXT",           # JSON: huella de voz de cada hablante {"0": [...]}, para reconocerlos después
    }
    for nombre, tipo in nuevas.items():
        if nombre not in columnas:
            con.execute(f"ALTER TABLE reuniones ADD COLUMN {nombre} {tipo}")
    # columnas sumadas después en otras tablas
    for tabla, nombre, tipo in (("puntos", "cita", "TEXT"), ("clientes", "instrucciones", "TEXT"),
                                # 1 = tiene que elegir su contraseña al entrar (se la creó el administrador)
                                ("usuarios", "cambiar_clave", "INTEGER NOT NULL DEFAULT 0")):
        if nombre not in {f["name"] for f in con.execute(f"PRAGMA table_info({tabla})")}:
            con.execute(f"ALTER TABLE {tabla} ADD COLUMN {nombre} {tipo}")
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
    for clave in ("segmentos", "hablantes", "mapa", *JSON_EXTRA):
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


def listar(usuario_id: int, buscar: str | None = None, limite: int = 200, cliente_id: int | None = None) -> list[dict]:
    sql = ("SELECT id, origen, titulo, grabada_en, duracion_seg, estado, idioma, actualizada_en, cliente_id, etiquetas,"
           " substr(coalesce(resumen,''),1,400) AS vista_previa FROM reuniones")
    sql += " WHERE estado != 'borrada' AND usuario_id=?"
    args: list = [usuario_id]
    if cliente_id is not None:
        sql += " AND cliente_id=?"
        args.append(cliente_id)
    if buscar:
        sql += " AND (titulo LIKE ? OR segmentos LIKE ? OR resumen LIKE ?)"
        args += [f"%{buscar}%"] * 3
    sql += " ORDER BY coalesce(grabada_en, creada_en) DESC LIMIT ?"
    args.append(limite)
    with _lock:
        filas = [dict(r) for r in _con.execute(sql, args).fetchall()]
    for f in filas:
        f["etiquetas"] = json.loads(f["etiquetas"]) if f["etiquetas"] else []
    return filas


def obtener(id_: int) -> dict | None:
    with _lock:
        fila = _con.execute("SELECT * FROM reuniones WHERE id=?", (id_,)).fetchone()
    if not fila:
        return None
    datos = dict(fila)
    datos["segmentos"] = json.loads(datos["segmentos"]) if datos["segmentos"] else []
    datos["hablantes"] = json.loads(datos["hablantes"]) if datos.get("hablantes") else {}
    datos["mapa"] = json.loads(datos["mapa"]) if datos.get("mapa") else None
    for clave, vacio in JSON_EXTRA.items():
        datos[clave] = json.loads(datos[clave]) if datos.get(clave) else type(vacio)()
    return datos


def borrar(id_: int) -> dict | None:
    """Marca la reunión como borrada (no se elimina la fila para que Plaud no la vuelva a bajar)."""
    datos = obtener(id_)
    if datos:
        actualizar(id_, estado="borrada", segmentos="[]", resumen=None, mapa=None)
        with _lock, _con:
            _con.execute("DELETE FROM preguntas WHERE reunion_id=?", (id_,))
            _con.execute("DELETE FROM puntos WHERE reunion_id=?", (id_,))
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


# ---- Puntos clave: tareas, decisiones, preguntas abiertas y fechas ----------------------------

TIPOS_PUNTO = ("tarea", "decision", "pregunta", "fecha")
_COLUMNAS_PUNTO = "id, reunion_id, tipo, texto, quien, cuando, fecha, hora, inicio, hecho, manual, cita"


def _punto(f) -> dict:
    d = dict(f)
    d["hecho"], d["manual"] = bool(d["hecho"]), bool(d["manual"])
    return d


def crear_punto(reunion_id: int, usuario_id: int, tipo: str, texto: str, quien: str | None = None,
                cuando: str | None = None, fecha: str | None = None, hora: str | None = None,
                inicio: float | None = None, manual: bool = False) -> int:
    with _lock, _con:
        return _con.execute(
            "INSERT INTO puntos (reunion_id, usuario_id, tipo, texto, quien, cuando, fecha, hora, inicio, manual, creada_en)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (reunion_id, usuario_id, tipo, texto, quien, cuando, fecha, hora, inicio, int(manual), _ahora())).lastrowid


def puntos(reunion_id: int) -> list[dict]:
    with _lock:
        return [_punto(f) for f in _con.execute(
            f"SELECT {_COLUMNAS_PUNTO} FROM puntos WHERE reunion_id=? ORDER BY coalesce(inicio, 1e12), id", (reunion_id,))]


def punto(id_: int, usuario_id: int) -> dict | None:
    with _lock:
        f = _con.execute(f"SELECT {_COLUMNAS_PUNTO} FROM puntos WHERE id=? AND usuario_id=?", (id_, usuario_id)).fetchone()
    return _punto(f) if f else None


def actualizar_punto(id_: int, **campos) -> None:
    columnas = ", ".join(f"{k}=?" for k in campos)
    with _lock, _con:
        _con.execute(f"UPDATE puntos SET {columnas} WHERE id=?", (*campos.values(), id_))


def borrar_punto(id_: int) -> None:
    with _lock, _con:
        _con.execute("DELETE FROM puntos WHERE id=?", (id_,))


def reemplazar_puntos(reunion_id: int, usuario_id: int, nuevos: list[dict]) -> None:
    """Guarda lo que sacó la IA. Lo escrito a mano se conserva, y lo ya tildado como hecho sigue tildado."""
    with _lock, _con:
        hechos = {(f["tipo"], f["texto"].strip().lower()) for f in _con.execute(
            "SELECT tipo, texto FROM puntos WHERE reunion_id=? AND hecho=1 AND manual=0", (reunion_id,))}
        _con.execute("DELETE FROM puntos WHERE reunion_id=? AND manual=0", (reunion_id,))
        ahora = _ahora()
        for p in nuevos:
            _con.execute(
                "INSERT INTO puntos (reunion_id, usuario_id, tipo, texto, quien, cuando, fecha, hora, inicio, hecho, cita,"
                " creada_en) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (reunion_id, usuario_id, p["tipo"], p["texto"], p.get("quien"), p.get("cuando"), p.get("fecha"),
                 p.get("hora"), p.get("inicio"), int((p["tipo"], p["texto"].strip().lower()) in hechos), p.get("cita"), ahora))


def con_error_de_dll() -> list[sqlite3.Row]:
    """Reuniones que fallaron porque a Windows le faltaba una DLL (p. ej. msvcp140.dll para Whisper)."""
    with _lock:
        return _con.execute(
            "SELECT * FROM reuniones WHERE estado='error' AND "
            "(error LIKE '%Could not find module%' OR error LIKE '%DLL load failed%') ORDER BY id").fetchall()


def pendientes_de_puntos() -> list[int]:
    """Reuniones a las que el usuario pidió (volver a) sacarles los puntos clave."""
    with _lock:
        return [f["id"] for f in _con.execute(
            "SELECT id FROM reuniones WHERE puntos_estado='pendiente' AND estado IN ('listo','error') ORDER BY id")]


def puntos_de_usuario(usuario_id: int, tipos: tuple[str, ...] = ("tarea",), solo_abiertos: bool = True,
                      cliente_id: int | None = None, limite: int = 500) -> list[dict]:
    """Puntos de todas las reuniones del usuario, con el título de la reunión de donde salen."""
    sql = (f"SELECT {', '.join('p.' + c for c in _COLUMNAS_PUNTO.split(', '))}, r.titulo AS reunion, r.grabada_en,"
           " r.cliente_id, c.nombre AS cliente FROM puntos p JOIN reuniones r ON r.id = p.reunion_id"
           " LEFT JOIN clientes c ON c.id = r.cliente_id"
           f" WHERE p.usuario_id=? AND r.estado != 'borrada' AND p.tipo IN ({','.join('?' * len(tipos))})")
    args: list = [usuario_id, *tipos]
    if solo_abiertos:
        sql += " AND p.hecho=0"
    if cliente_id is not None:
        sql += " AND r.cliente_id=?"
        args.append(cliente_id)
    sql += " ORDER BY p.hecho, coalesce(p.fecha, '9999'), coalesce(r.grabada_en, r.creada_en) DESC, p.id LIMIT ?"
    with _lock:
        return [_punto(f) for f in _con.execute(sql, (*args, limite))]


# ---- Clientes (carpetas) ---------------------------------------------------------------------

def clientes(usuario_id: int) -> list[dict]:
    with _lock:
        return [dict(f) for f in _con.execute(
            "SELECT c.id, c.nombre, c.notas, c.idioma, c.palabras, c.instrucciones,"
            " (SELECT count(*) FROM reuniones r WHERE r.cliente_id=c.id AND r.estado != 'borrada') AS reuniones,"
            " (SELECT count(*) FROM puntos p JOIN reuniones r ON r.id=p.reunion_id WHERE r.cliente_id=c.id"
            "   AND r.estado != 'borrada' AND p.tipo='tarea' AND p.hecho=0) AS pendientes"
            " FROM clientes c WHERE c.usuario_id=? ORDER BY c.nombre COLLATE NOCASE", (usuario_id,))]


def cliente(id_: int | None, usuario_id: int) -> dict | None:
    if id_ is None:
        return None
    with _lock:
        f = _con.execute("SELECT id, nombre, notas, idioma, palabras, instrucciones FROM clientes WHERE id=? AND usuario_id=?",
                         (id_, usuario_id)).fetchone()
    return dict(f) if f else None


def crear_cliente(usuario_id: int, nombre: str) -> int:
    with _lock, _con:
        return _con.execute("INSERT INTO clientes (usuario_id, nombre, creado_en) VALUES (?,?,?)",
                            (usuario_id, nombre, _ahora())).lastrowid


def actualizar_cliente(id_: int, **campos) -> None:
    columnas = ", ".join(f"{k}=?" for k in campos)
    with _lock, _con:
        _con.execute(f"UPDATE clientes SET {columnas} WHERE id=?", (*campos.values(), id_))


def borrar_cliente(id_: int) -> None:
    """Las reuniones no se borran: quedan sin cliente."""
    with _lock, _con:
        _con.execute("UPDATE reuniones SET cliente_id=NULL WHERE cliente_id=?", (id_,))
        _con.execute("DELETE FROM clientes WHERE id=?", (id_,))


# ---- Vocabulario propio y correcciones -------------------------------------------------------

def vocabulario(usuario_id: int) -> dict:
    with _lock:
        f = _con.execute("SELECT palabras, reemplazos FROM vocabulario WHERE usuario_id=?", (usuario_id,)).fetchone()
    return {"palabras": f["palabras"], "reemplazos": json.loads(f["reemplazos"])} if f else {"palabras": "", "reemplazos": []}


def guardar_vocabulario(usuario_id: int, palabras: str, reemplazos: list[dict]) -> None:
    with _lock, _con:
        _con.execute(
            "INSERT INTO vocabulario (usuario_id, palabras, reemplazos) VALUES (?,?,?)"
            " ON CONFLICT(usuario_id) DO UPDATE SET palabras=excluded.palabras, reemplazos=excluded.reemplazos",
            (usuario_id, palabras, json.dumps(reemplazos, ensure_ascii=False)))


def reuniones_con_texto(usuario_id: int) -> list[dict]:
    """Para buscar en todas las grabaciones: id, título, fecha y segmentos de cada una."""
    with _lock:
        filas = _con.execute(
            "SELECT id, titulo, grabada_en, creada_en, segmentos, resumen, notas, hablantes FROM reuniones"
            " WHERE usuario_id=? AND estado != 'borrada' ORDER BY coalesce(grabada_en, creada_en) DESC", (usuario_id,)).fetchall()
    return [dict(f) for f in filas]


# ---- Fotos de una reunión --------------------------------------------------------------------

def crear_foto(reunion_id: int, usuario_id: int, archivo: str, seg: float | None, nota: str | None) -> int:
    with _lock, _con:
        return _con.execute("INSERT INTO fotos (reunion_id, usuario_id, seg, nota, archivo, creada_en) VALUES (?,?,?,?,?,?)",
                            (reunion_id, usuario_id, seg, nota, archivo, _ahora())).lastrowid


def fotos(reunion_id: int) -> list[dict]:
    with _lock:
        return [dict(f) for f in _con.execute(
            "SELECT id, seg, nota FROM fotos WHERE reunion_id=? ORDER BY coalesce(seg, 1e12), id", (reunion_id,))]


def foto(id_: int, usuario_id: int) -> dict | None:
    with _lock:
        f = _con.execute("SELECT * FROM fotos WHERE id=? AND usuario_id=?", (id_, usuario_id)).fetchone()
    return dict(f) if f else None


def borrar_foto(id_: int) -> None:
    with _lock, _con:
        _con.execute("DELETE FROM fotos WHERE id=?", (id_,))


def archivos_de_fotos(reunion_id: int) -> list[str]:
    with _lock:
        return [f["archivo"] for f in _con.execute("SELECT archivo FROM fotos WHERE reunion_id=?", (reunion_id,))]


# ---- Voces conocidas -------------------------------------------------------------------------

def voces_conocidas(usuario_id: int) -> list[dict]:
    with _lock:
        return [{"nombre": f["nombre"], "vector": json.loads(f["vector"]), "muestras": f["muestras"]}
                for f in _con.execute("SELECT nombre, vector, muestras FROM voces WHERE usuario_id=?", (usuario_id,))]


def guardar_voz(usuario_id: int, nombre: str, vector: list[float], muestras: int) -> None:
    with _lock, _con:
        _con.execute(
            "INSERT INTO voces (usuario_id, nombre, vector, muestras) VALUES (?,?,?,?)"
            " ON CONFLICT(usuario_id, nombre) DO UPDATE SET vector=excluded.vector, muestras=excluded.muestras",
            (usuario_id, nombre, json.dumps(vector), muestras))


def nombres_de_voces(usuario_id: int) -> list[dict]:
    with _lock:
        return [dict(f) for f in _con.execute(
            "SELECT nombre, muestras FROM voces WHERE usuario_id=? ORDER BY nombre COLLATE NOCASE", (usuario_id,))]


def olvidar_voz(usuario_id: int, nombre: str) -> None:
    with _lock, _con:
        _con.execute("DELETE FROM voces WHERE usuario_id=? AND nombre=?", (usuario_id, nombre))


# ---- Preguntas sobre todas las grabaciones ---------------------------------------------------

def crear_pregunta_general(usuario_id: int, pregunta: str) -> int:
    with _lock, _con:
        return _con.execute("INSERT INTO preguntas_generales (usuario_id, pregunta, creada_en) VALUES (?,?,?)",
                            (usuario_id, pregunta, _ahora())).lastrowid


def preguntas_generales(usuario_id: int, limite: int = 50) -> list[dict]:
    with _lock:
        filas = [dict(f) for f in _con.execute(
            "SELECT id, pregunta, respuesta, fuentes, estado, creada_en FROM preguntas_generales WHERE usuario_id=?"
            " ORDER BY id DESC LIMIT ?", (usuario_id, limite))]
    for f in filas:
        f["fuentes"] = json.loads(f["fuentes"]) if f["fuentes"] else []
    return list(reversed(filas))


def preguntas_generales_pendientes() -> list[dict]:
    with _lock:
        return [dict(f) for f in _con.execute(
            "SELECT * FROM preguntas_generales WHERE estado IN ('pendiente','pensando') ORDER BY id")]


def actualizar_pregunta_general(id_: int, **campos) -> None:
    if "fuentes" in campos and not isinstance(campos["fuentes"], str):
        campos["fuentes"] = json.dumps(campos["fuentes"], ensure_ascii=False)
    columnas = ", ".join(f"{k}=?" for k in campos)
    with _lock, _con:
        _con.execute(f"UPDATE preguntas_generales SET {columnas} WHERE id=?", (*campos.values(), id_))


def borrar_preguntas_generales(usuario_id: int) -> None:
    with _lock, _con:
        _con.execute("DELETE FROM preguntas_generales WHERE usuario_id=?", (usuario_id,))


# ---- Audios viejos ---------------------------------------------------------------------------

def audios_viejos(dias: int) -> list[dict]:
    """Reuniones terminadas con audio guardado y grabadas hace más de tantos días."""
    with _lock:
        return [dict(f) for f in _con.execute(
            "SELECT id, archivo_audio FROM reuniones WHERE estado='listo' AND archivo_audio IS NOT NULL"
            " AND julianday('now') - julianday(substr(coalesce(grabada_en, creada_en), 1, 19)) > ?", (dias,))]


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
        return [dict(f) for f in _con.execute("SELECT id, usuario, nombre, es_admin, creado_en, cambiar_clave FROM usuarios ORDER BY id")]


def usuario_por_nombre(usuario: str) -> dict | None:
    with _lock:
        f = _con.execute("SELECT * FROM usuarios WHERE usuario=?", (usuario,)).fetchone()
    return dict(f) if f else None


def crear_usuario(usuario: str, nombre: str, contrasena: str, es_admin: bool = False,
                  cambiar_clave: bool = False) -> int:
    with _lock, _con:
        primero = _con.execute("SELECT count(*) FROM usuarios").fetchone()[0] == 0
        cur = _con.execute(
            "INSERT INTO usuarios (usuario, nombre, hash, es_admin, creado_en, cambiar_clave) VALUES (?,?,?,?,?,?)",
            (usuario, nombre, _hash_contrasena(contrasena), int(es_admin or primero), _ahora(), int(cambiar_clave)),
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


def cambiar_contrasena(usuario_id: int, contrasena: str, temporal: bool = False) -> None:
    """temporal=True: la puso el administrador, así que el usuario la tiene que cambiar al entrar."""
    with _lock, _con:
        _con.execute("UPDATE usuarios SET hash=?, cambiar_clave=? WHERE id=?",
                     (_hash_contrasena(contrasena), int(temporal), usuario_id))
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
            "SELECT u.id, u.usuario, u.nombre, u.es_admin, u.cambiar_clave FROM sesiones s JOIN usuarios u ON u.id = s.usuario_id"
            " WHERE s.token_hash=?", (hashlib.sha256(token.encode()).hexdigest(),)
        ).fetchone()
    return dict(f) if f else None


def cerrar_sesion(token: str) -> None:
    with _lock, _con:
        _con.execute("DELETE FROM sesiones WHERE token_hash=?", (hashlib.sha256(token.encode()).hexdigest(),))
