"""Base de datos SQLite: usuarios, sesiones y una fila por reunión."""
import hashlib
import json
import logging
import re
import secrets
import sqlite3
import threading
import unicodedata
from datetime import datetime, timezone

from . import config

log = logging.getLogger("db")
_lock = threading.RLock()  # una sola conexión escribe; las lecturas van por conexiones propias de cada hilo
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
-- Qué clases ya se mandaron a la app de estudio (ver enviar.py)
CREATE TABLE IF NOT EXISTS envios (
    reunion_id INTEGER PRIMARY KEY REFERENCES reuniones(id) ON DELETE CASCADE,
    actualizada_en TEXT,                    -- versión de la reunión que ya se mandó
    huella     TEXT,                        -- hash de lo último que se mandó
    intentos   INTEGER NOT NULL DEFAULT 0,  -- fallos seguidos
    proximo    REAL NOT NULL DEFAULT 0      -- no reintentar antes de esta hora (epoch)
);
CREATE TABLE IF NOT EXISTS sesiones (
    token_hash TEXT PRIMARY KEY,
    usuario_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
    creada_en  TEXT NOT NULL
);
-- Copia del texto de cada reunión lista para buscar: en minúsculas y sin tildes, una frase por línea.
-- Así buscar no tiene que abrir y convertir la transcripción entera de todas las reuniones cada vez.
CREATE TABLE IF NOT EXISTS busqueda (
    reunion_id INTEGER PRIMARY KEY,
    usuario_id INTEGER,
    fecha      TEXT,                        -- coalesce(grabada_en, creada_en), para ordenar
    titulo     TEXT NOT NULL DEFAULT '',
    otros      TEXT NOT NULL DEFAULT '',    -- resumen y notas
    lineas     TEXT NOT NULL DEFAULT ''     -- una frase de la transcripción por línea
);
CREATE INDEX IF NOT EXISTS busqueda_usuario ON busqueda(usuario_id, fecha DESC);
"""

# Se crean después de sumar las columnas nuevas (algunas no existen en bases viejas)
INDICES = """
CREATE INDEX IF NOT EXISTS reuniones_estado ON reuniones(estado);
CREATE INDEX IF NOT EXISTS reuniones_cliente ON reuniones(cliente_id);
CREATE INDEX IF NOT EXISTS reuniones_puntos_pendientes ON reuniones(puntos_estado) WHERE puntos_estado='pendiente';
-- La lista de reuniones sale entera de este índice, sin leer la transcripción de cada una
CREATE INDEX IF NOT EXISTS reuniones_lista ON reuniones(
    usuario_id, coalesce(grabada_en, creada_en) DESC, estado, cliente_id, id, origen, titulo, grabada_en, duracion_seg,
    idioma, actualizada_en, etiquetas, substr(coalesce(resumen,''),1,400));
-- Los datos chicos de cada reunión que piden las listas de pendientes, sin pasar por la transcripción
CREATE INDEX IF NOT EXISTS reuniones_datos ON reuniones(id, estado, cliente_id, titulo, grabada_en, creada_en);
CREATE INDEX IF NOT EXISTS puntos_usuario ON puntos(usuario_id, tipo, hecho);
CREATE INDEX IF NOT EXISTS preguntas_reunion ON preguntas(reunion_id);
CREATE INDEX IF NOT EXISTS preguntas_estado ON preguntas(estado);
CREATE INDEX IF NOT EXISTS fotos_reunion ON fotos(reunion_id);
CREATE INDEX IF NOT EXISTS clientes_usuario ON clientes(usuario_id);
CREATE INDEX IF NOT EXISTS sesiones_usuario ON sesiones(usuario_id);
"""


def _ahora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _abrir() -> sqlite3.Connection:
    con = sqlite3.connect(config.BASE, check_same_thread=False, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=NORMAL")   # con WAL es seguro ante cortes y escribe varias veces más rápido
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA temp_store=MEMORY")
    con.execute("PRAGMA cache_size=-8192")     # 8 MB por conexión; lo demás lo lee directo del archivo (mmap)
    con.execute("PRAGMA mmap_size=1073741824")
    return con


def conectar() -> sqlite3.Connection:
    con = _abrir()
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
    con.executescript(INDICES)
    con.commit()
    return con


_con = conectar()
_hilo = threading.local()


def _leer() -> sqlite3.Connection:
    """Conexión de solo lectura propia de cada hilo: varios teléfonos leen a la vez sin esperarse entre sí
    ni esperar a quien está escribiendo (la base está en modo WAL)."""
    con = getattr(_hilo, "con", None)
    if con is None or getattr(_hilo, "base", None) != str(config.BASE):
        con = _abrir()
        con.execute("PRAGMA query_only=ON")
        _hilo.con, _hilo.base = con, str(config.BASE)
    return con


def _json(texto, vacio):
    """Lee una columna JSON. Si quedó mal guardada devuelve el valor vacío en vez de romper todo."""
    if not texto:
        return vacio
    try:
        valor = json.loads(texto)
    except ValueError:
        return vacio
    return valor if isinstance(valor, type(vacio)) or vacio is None else vacio


# ---- Texto listo para buscar -----------------------------------------------------------------

_TILDES = re.compile("[\u0300-\u036f\u1ab0-\u1aff\u1dc0-\u1dff\u20d0-\u20ff\ufe20-\ufe2f]")


def plano(texto: str) -> str:
    """Minúsculas y sin tildes, para que "medicion" encuentre "medición"."""
    texto = texto.lower()
    if texto.isascii():
        return texto
    return _TILDES.sub("", unicodedata.normalize("NFD", texto))


def _indexar(con: sqlite3.Connection, id_: int) -> None:
    """Rehace la copia para buscar de una reunión. Se llama dentro de la misma escritura que la cambia."""
    f = con.execute("SELECT usuario_id, estado, titulo, resumen, notas, segmentos, coalesce(grabada_en, creada_en) AS fecha"
                    " FROM reuniones WHERE id=?", (id_,)).fetchone()
    if not f or f["estado"] == "borrada":
        con.execute("DELETE FROM busqueda WHERE reunion_id=?", (id_,))
        return
    lineas = "\n".join(plano(str(s.get("texto") or "")).replace("\n", " ")
                       for s in _json(f["segmentos"], []) if isinstance(s, dict))
    con.execute("INSERT OR REPLACE INTO busqueda (reunion_id, usuario_id, fecha, titulo, otros, lineas) VALUES (?,?,?,?,?,?)",
                (id_, f["usuario_id"], f["fecha"], plano(f["titulo"] or ""),
                 plano((f["resumen"] or "") + " " + (f["notas"] or "")), lineas))


def _indexar_lo_que_falte() -> None:
    """Al arrancar con una base de antes de esta mejora, arma la copia para buscar de lo que ya había."""
    with _lock, _con:
        faltan = [f["id"] for f in _con.execute(
            "SELECT r.id FROM reuniones r LEFT JOIN busqueda b ON b.reunion_id = r.id"
            " WHERE b.reunion_id IS NULL AND r.estado != 'borrada'")]
        for id_ in faltan:
            _indexar(_con, id_)
    if faltan:
        log.info("Preparé %s reuniones para la búsqueda rápida", len(faltan))


_indexar_lo_que_falte()
_CAMPOS_BUSCABLES = {"titulo", "resumen", "notas", "segmentos", "estado", "usuario_id"}


def existe(origen_id: str) -> bool:
    return _leer().execute("SELECT 1 FROM reuniones WHERE origen_id=?", (origen_id,)).fetchone() is not None


def crear(usuario_id: int, origen: str, origen_id: str, titulo: str, grabada_en: str | None,
          duracion_seg: int | None, archivo_audio: str | None, estado: str = "pendiente") -> int:
    ahora = _ahora()
    with _lock, _con:
        cur = _con.execute(
            "INSERT INTO reuniones (usuario_id, origen, origen_id, titulo, grabada_en, duracion_seg, archivo_audio,"
            " estado, creada_en, actualizada_en) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (usuario_id, origen, origen_id, titulo, grabada_en, duracion_seg, archivo_audio, estado, ahora, ahora),
        )
        _indexar(_con, cur.lastrowid)
        return cur.lastrowid


def actualizar(id_: int, **campos) -> None:
    for clave in ("segmentos", "hablantes", "mapa", *JSON_EXTRA):
        if clave in campos and campos[clave] is not None and not isinstance(campos[clave], str):
            # allow_nan=False: un número infinito guardado acá haría que la reunión no se pueda abrir nunca más
            campos[clave] = json.dumps(campos[clave], ensure_ascii=False, allow_nan=False)
    buscable = not _CAMPOS_BUSCABLES.isdisjoint(campos)
    campos["actualizada_en"] = _ahora()
    columnas = ", ".join(f"{k}=?" for k in campos)
    with _lock, _con:
        _con.execute(f"UPDATE reuniones SET {columnas} WHERE id=?", (*campos.values(), id_))
        if buscable:
            _indexar(_con, id_)


def pendientes(usuario_id: int | None = None) -> list[sqlite3.Row]:
    sql = "SELECT * FROM reuniones WHERE estado IN ('pendiente','descargando','transcribiendo','resumiendo')"
    args: list = []
    if usuario_id is not None:
        sql += " AND usuario_id=?"
        args.append(usuario_id)
    return _leer().execute(sql + " ORDER BY id", args).fetchall()


def contar_pendientes(usuario_id: int) -> int:
    """Cuántas reuniones del usuario están en cola o procesándose (sin leer sus transcripciones)."""
    return _leer().execute(
        "SELECT count(*) FROM reuniones WHERE estado IN ('pendiente','descargando','transcribiendo','resumiendo')"
        " AND usuario_id=?", (usuario_id,)).fetchone()[0]


def listar(usuario_id: int, buscar: str | None = None, limite: int = 200, cliente_id: int | None = None) -> list[dict]:
    sql = ("SELECT r.id, r.origen, r.titulo, r.grabada_en, r.duracion_seg, r.estado, r.idioma, r.actualizada_en,"
           " r.cliente_id, r.etiquetas, substr(coalesce(r.resumen,''),1,400) AS vista_previa FROM reuniones r")
    args: list = []
    if buscar and plano(buscar).strip():
        # la búsqueda mira la copia sin tildes; instr busca el texto tal cual (% y _ no son comodines)
        sql += (" JOIN busqueda b ON b.reunion_id = r.id AND (instr(b.titulo, ?) OR instr(b.lineas, ?) OR instr(b.otros, ?))")
        args += [plano(buscar).strip()] * 3
    sql += " WHERE r.usuario_id=? AND r.estado != 'borrada'"
    args.append(usuario_id)
    if cliente_id is not None:
        sql += " AND r.cliente_id=?"
        args.append(cliente_id)
    sql += " ORDER BY coalesce(r.grabada_en, r.creada_en) DESC LIMIT ?"
    args.append(limite)
    filas = [dict(r) for r in _leer().execute(sql, args).fetchall()]
    for f in filas:
        f["etiquetas"] = _json(f["etiquetas"], [])
    return filas


def listar_json(usuario_id: int, buscar: str | None = None, limite: int = 200, cliente_id: int | None = None) -> str:
    """La misma lista que `listar`, ya armada como texto JSON por la base en un solo paso (mucho más rápido cuando
    hay varios teléfonos pidiendo a la vez). Si la base no puede, se arma por el camino de siempre."""
    args: list = []
    filtro = ""
    if buscar and plano(buscar).strip():
        filtro = " JOIN busqueda b ON b.reunion_id = r.id AND (instr(b.titulo, ?) OR instr(b.lineas, ?) OR instr(b.otros, ?))"
        args += [plano(buscar).strip()] * 3
    sql = ("SELECT coalesce(json_group_array(json(fila)), '[]') FROM (SELECT json_object('id', r.id, 'origen', r.origen,"
           " 'titulo', r.titulo, 'grabada_en', r.grabada_en, 'duracion_seg', r.duracion_seg, 'estado', r.estado,"
           " 'idioma', r.idioma, 'actualizada_en', r.actualizada_en, 'cliente_id', r.cliente_id,"
           " 'etiquetas', json(CASE WHEN json_valid(r.etiquetas) THEN r.etiquetas ELSE '[]' END),"
           " 'vista_previa', substr(coalesce(r.resumen,''),1,400)) AS fila FROM reuniones r" + filtro
           + " WHERE r.usuario_id=? AND r.estado != 'borrada'")
    args.append(usuario_id)
    if cliente_id is not None:
        sql += " AND r.cliente_id=?"
        args.append(cliente_id)
    sql += " ORDER BY coalesce(r.grabada_en, r.creada_en) DESC LIMIT ?)"
    try:
        return _leer().execute(sql, (*args, limite)).fetchone()[0]
    except sqlite3.OperationalError:
        return json.dumps(listar(usuario_id, buscar, limite, cliente_id), ensure_ascii=False)


def dueno(id_: int) -> tuple[int | None, str] | None:
    """(usuario dueño, estado) de una reunión, sin leer la transcripción. Para chequear permisos rápido."""
    f = _leer().execute("SELECT usuario_id, estado FROM reuniones WHERE id=?", (id_,)).fetchone()
    return (f["usuario_id"], f["estado"]) if f else None


def cruda(id_: int) -> dict | None:
    """La fila tal cual está guardada (las columnas JSON como texto, sin convertir)."""
    fila = _leer().execute("SELECT * FROM reuniones WHERE id=?", (id_,)).fetchone()
    return dict(fila) if fila else None


def obtener(id_: int) -> dict | None:
    datos = cruda(id_)
    if not datos:
        return None
    datos["segmentos"] = [s for s in _json(datos["segmentos"], []) if isinstance(s, dict) and "texto" in s]
    datos["hablantes"] = _json(datos.get("hablantes"), {})
    datos["mapa"] = _json(datos.get("mapa"), None)
    if not isinstance(datos["mapa"], dict):
        datos["mapa"] = None
    for clave, vacio in JSON_EXTRA.items():
        datos[clave] = _json(datos.get(clave), type(vacio)())
    return datos


def borrar(id_: int) -> dict | None:
    """Marca la reunión como borrada (no se elimina la fila para que Plaud no la vuelva a bajar)."""
    datos = obtener(id_)
    if datos:
        actualizar(id_, estado="borrada", segmentos="[]", resumen=None, mapa=None)
        with _lock, _con:
            _con.execute("DELETE FROM preguntas WHERE reunion_id=?", (id_,))
            _con.execute("DELETE FROM puntos WHERE reunion_id=?", (id_,))
            _con.execute("DELETE FROM fotos WHERE reunion_id=?", (id_,))
    return datos


# ---- Preguntas a una grabación ---------------------------------------------------------------

def crear_pregunta(reunion_id: int, pregunta: str) -> int:
    with _lock, _con:
        return _con.execute("INSERT INTO preguntas (reunion_id, pregunta, creada_en) VALUES (?,?,?)",
                            (reunion_id, pregunta, _ahora())).lastrowid


def preguntas(reunion_id: int) -> list[dict]:
    return [dict(f) for f in _leer().execute(
        "SELECT id, pregunta, respuesta, estado, creada_en FROM preguntas WHERE reunion_id=? ORDER BY id",
        (reunion_id,))]


def preguntas_pendientes() -> list[dict]:
    return [dict(f) for f in _leer().execute(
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
    return [_punto(f) for f in _leer().execute(
        f"SELECT {_COLUMNAS_PUNTO} FROM puntos WHERE reunion_id=? ORDER BY coalesce(inicio, 1e12), id", (reunion_id,))]


def punto(id_: int, usuario_id: int) -> dict | None:
    f = _leer().execute(f"SELECT {_COLUMNAS_PUNTO} FROM puntos WHERE id=? AND usuario_id=?", (id_, usuario_id)).fetchone()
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
    return _leer().execute(
        "SELECT * FROM reuniones WHERE estado='error' AND "
        "(error LIKE '%Could not find module%' OR error LIKE '%DLL load failed%') ORDER BY id").fetchall()


def pendientes_de_puntos() -> list[int]:
    """Reuniones a las que el usuario pidió (volver a) sacarles los puntos clave."""
    return [f["id"] for f in _leer().execute(
        "SELECT id FROM reuniones WHERE puntos_estado='pendiente' AND estado IN ('listo','error') ORDER BY id")]


def _sql_puntos_de_usuario(columnas: str, usuario_id: int, tipos: tuple[str, ...], solo_abiertos: bool,
                           cliente_id: int | None, limite: int) -> tuple[str, list]:
    # INDEXED BY: los datos de la reunión salen del índice chico, sin recorrer la transcripción de cada una
    sql = (f"SELECT {columnas} FROM puntos p JOIN reuniones r INDEXED BY reuniones_datos ON r.id = p.reunion_id"
           " LEFT JOIN clientes c ON c.id = r.cliente_id"
           f" WHERE p.usuario_id=? AND r.estado != 'borrada' AND p.tipo IN ({','.join('?' * len(tipos))})")
    args: list = [usuario_id, *tipos]
    if solo_abiertos:
        sql += " AND p.hecho=0"
    if cliente_id is not None:
        sql += " AND r.cliente_id=?"
        args.append(cliente_id)
    sql += " ORDER BY p.hecho, coalesce(p.fecha, '9999'), coalesce(r.grabada_en, r.creada_en) DESC, p.id LIMIT ?"
    return sql, [*args, limite]


def puntos_de_usuario(usuario_id: int, tipos: tuple[str, ...] = ("tarea",), solo_abiertos: bool = True,
                      cliente_id: int | None = None, limite: int = 500) -> list[dict]:
    """Puntos de todas las reuniones del usuario, con el título de la reunión de donde salen."""
    columnas = (f"{', '.join('p.' + c for c in _COLUMNAS_PUNTO.split(', '))}, r.titulo AS reunion, r.grabada_en,"
                " r.cliente_id, c.nombre AS cliente")
    sql, args = _sql_puntos_de_usuario(columnas, usuario_id, tipos, solo_abiertos, cliente_id, limite)
    return [_punto(f) for f in _leer().execute(sql, args)]


def puntos_de_usuario_json(usuario_id: int, tipos: tuple[str, ...] = ("tarea",), solo_abiertos: bool = True,
                           cliente_id: int | None = None, limite: int = 500) -> str:
    """Lo mismo que `puntos_de_usuario`, ya armado como texto JSON por la base en un solo paso."""
    def si_no(columna: str) -> str:
        return f"json(CASE WHEN {columna} THEN 'true' ELSE 'false' END)"

    pares = ", ".join(f"'{c}', " + (si_no("p." + c) if c in ("hecho", "manual") else "p." + c)
                      for c in _COLUMNAS_PUNTO.split(", "))
    fila = (f"json_object({pares}, 'reunion', r.titulo, 'grabada_en', r.grabada_en, 'cliente_id', r.cliente_id,"
            " 'cliente', c.nombre) AS fila")
    sql, args = _sql_puntos_de_usuario(fila, usuario_id, tipos, solo_abiertos, cliente_id, limite)
    try:
        return _leer().execute(f"SELECT coalesce(json_group_array(json(fila)), '[]') FROM ({sql})", args).fetchone()[0]
    except sqlite3.OperationalError:
        return json.dumps(puntos_de_usuario(usuario_id, tipos, solo_abiertos, cliente_id, limite), ensure_ascii=False)


# ---- Clientes (carpetas) ---------------------------------------------------------------------

def clientes(usuario_id: int) -> list[dict]:
    return [dict(f) for f in _leer().execute(
        "SELECT c.id, c.nombre, c.notas, c.idioma, c.palabras, c.instrucciones,"
        " (SELECT count(*) FROM reuniones r WHERE r.cliente_id=c.id AND r.estado != 'borrada') AS reuniones,"
        " (SELECT count(*) FROM puntos p JOIN reuniones r ON r.id=p.reunion_id WHERE r.cliente_id=c.id"
        "   AND r.estado != 'borrada' AND p.tipo='tarea' AND p.hecho=0) AS pendientes"
        " FROM clientes c WHERE c.usuario_id=? ORDER BY c.nombre COLLATE NOCASE", (usuario_id,))]


def cliente(id_: int | None, usuario_id: int) -> dict | None:
    if id_ is None:
        return None
    f = _leer().execute("SELECT id, nombre, notas, idioma, palabras, instrucciones FROM clientes WHERE id=? AND usuario_id=?",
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
    f = _leer().execute("SELECT palabras, reemplazos FROM vocabulario WHERE usuario_id=?", (usuario_id,)).fetchone()
    return {"palabras": f["palabras"], "reemplazos": _json(f["reemplazos"], [])} if f else {"palabras": "", "reemplazos": []}


def guardar_vocabulario(usuario_id: int, palabras: str, reemplazos: list[dict]) -> None:
    with _lock, _con:
        _con.execute(
            "INSERT INTO vocabulario (usuario_id, palabras, reemplazos) VALUES (?,?,?)"
            " ON CONFLICT(usuario_id) DO UPDATE SET palabras=excluded.palabras, reemplazos=excluded.reemplazos",
            (usuario_id, palabras, json.dumps(reemplazos, ensure_ascii=False)))


def candidatas(usuario_id: int, palabras: list[str]) -> list[dict]:
    """Reuniones del usuario donde aparecen todas las palabras (ya en minúsculas y sin tildes), de la más nueva a la
    más vieja. La base descarta el resto sin que haya que abrir cada transcripción."""
    filtro = " AND ".join("(instr(lineas, ?) OR instr(otros, ?) OR instr(titulo, ?))" for _ in palabras) or "1"
    args = [p for palabra in palabras for p in (palabra,) * 3]
    return [dict(f) for f in _leer().execute(
        f"SELECT reunion_id AS id, fecha, titulo, otros, lineas FROM busqueda WHERE usuario_id=? AND {filtro}"
        " ORDER BY fecha DESC", (usuario_id, *args))]


def para_mostrar(id_: int) -> dict | None:
    """Lo que se muestra de una reunión encontrada: título, frases y nombres de quienes hablan."""
    f = _leer().execute("SELECT id, titulo, segmentos, hablantes FROM reuniones WHERE id=?", (id_,)).fetchone()
    if not f:
        return None
    return {"id": f["id"], "titulo": f["titulo"], "hablantes": _json(f["hablantes"], {}),
            "segmentos": [s for s in _json(f["segmentos"], []) if isinstance(s, dict) and "texto" in s]}


def reuniones_con_texto(usuario_id: int) -> list[dict]:
    """Todas las reuniones del usuario con su texto (para las preguntas sobre todas las grabaciones)."""
    filas = _leer().execute(
        "SELECT id, titulo, grabada_en, creada_en, segmentos, resumen, notas, hablantes FROM reuniones"
        " WHERE usuario_id=? AND estado != 'borrada' ORDER BY coalesce(grabada_en, creada_en) DESC", (usuario_id,)).fetchall()
    return [dict(f) for f in filas]


def puntos_por_reunion(usuario_id: int) -> dict[int, list[dict]]:
    """Los puntos clave de todas las reuniones del usuario en una sola consulta."""
    salida: dict[int, list[dict]] = {}
    for f in _leer().execute(f"SELECT {_COLUMNAS_PUNTO} FROM puntos WHERE usuario_id=? ORDER BY coalesce(inicio, 1e12), id",
                             (usuario_id,)):
        salida.setdefault(f["reunion_id"], []).append(_punto(f))
    return salida


# ---- Fotos de una reunión --------------------------------------------------------------------

def crear_foto(reunion_id: int, usuario_id: int, archivo: str, seg: float | None, nota: str | None) -> int:
    with _lock, _con:
        return _con.execute("INSERT INTO fotos (reunion_id, usuario_id, seg, nota, archivo, creada_en) VALUES (?,?,?,?,?,?)",
                            (reunion_id, usuario_id, seg, nota, archivo, _ahora())).lastrowid


def fotos(reunion_id: int) -> list[dict]:
    return [dict(f) for f in _leer().execute(
        "SELECT id, seg, nota FROM fotos WHERE reunion_id=? ORDER BY coalesce(seg, 1e12), id", (reunion_id,))]


def foto(id_: int, usuario_id: int) -> dict | None:
    f = _leer().execute("SELECT * FROM fotos WHERE id=? AND usuario_id=?", (id_, usuario_id)).fetchone()
    return dict(f) if f else None


def borrar_foto(id_: int) -> None:
    with _lock, _con:
        _con.execute("DELETE FROM fotos WHERE id=?", (id_,))


def archivos_de_fotos(reunion_id: int) -> list[str]:
    return [f["archivo"] for f in _leer().execute("SELECT archivo FROM fotos WHERE reunion_id=?", (reunion_id,))]


# ---- Voces conocidas -------------------------------------------------------------------------

def voces_conocidas(usuario_id: int) -> list[dict]:
    return [{"nombre": f["nombre"], "vector": json.loads(f["vector"]), "muestras": f["muestras"]}
            for f in _leer().execute("SELECT nombre, vector, muestras FROM voces WHERE usuario_id=?", (usuario_id,))]


def guardar_voz(usuario_id: int, nombre: str, vector: list[float], muestras: int) -> None:
    with _lock, _con:
        _con.execute(
            "INSERT INTO voces (usuario_id, nombre, vector, muestras) VALUES (?,?,?,?)"
            " ON CONFLICT(usuario_id, nombre) DO UPDATE SET vector=excluded.vector, muestras=excluded.muestras",
            (usuario_id, nombre, json.dumps(vector), muestras))


def nombres_de_voces(usuario_id: int) -> list[dict]:
    return [dict(f) for f in _leer().execute(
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
    filas = [dict(f) for f in _leer().execute(
        "SELECT id, pregunta, respuesta, fuentes, estado, creada_en FROM preguntas_generales WHERE usuario_id=?"
        " ORDER BY id DESC LIMIT ?", (usuario_id, limite))]
    for f in filas:
        f["fuentes"] = json.loads(f["fuentes"]) if f["fuentes"] else []
    return list(reversed(filas))


def preguntas_generales_pendientes() -> list[dict]:
    return [dict(f) for f in _leer().execute(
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

def envios_pendientes(usuario_id: int, ahora: float) -> list[dict]:
    """Reuniones terminadas de un usuario que la app de estudio todavía no tiene, o que cambiaron desde que se mandaron."""
    return [dict(f) for f in _leer().execute(
        "SELECT r.id, e.huella, coalesce(e.intentos, 0) AS intentos FROM reuniones r"
        " LEFT JOIN envios e ON e.reunion_id = r.id"
        " WHERE r.usuario_id=? AND r.estado='listo' AND coalesce(r.segmentos, '[]') != '[]'"
        " AND (e.actualizada_en IS NULL OR e.actualizada_en != r.actualizada_en) AND coalesce(e.proximo, 0) <= ?"
        " ORDER BY r.id", (usuario_id, ahora))]


def envio_hecho(reunion_id: int, actualizada_en: str, huella: str) -> None:
    with _lock, _con:
        _con.execute("INSERT INTO envios (reunion_id, actualizada_en, huella) VALUES (?,?,?) ON CONFLICT(reunion_id)"
                     " DO UPDATE SET actualizada_en=excluded.actualizada_en, huella=excluded.huella, intentos=0, proximo=0",
                     (reunion_id, actualizada_en, huella))


def envio_fallido(reunion_id: int, intentos: int, proximo: float) -> None:
    with _lock, _con:
        _con.execute("INSERT INTO envios (reunion_id, intentos, proximo) VALUES (?,?,?) ON CONFLICT(reunion_id)"
                     " DO UPDATE SET intentos=excluded.intentos, proximo=excluded.proximo", (reunion_id, intentos, proximo))


def audios_viejos(dias: int) -> list[dict]:
    """Reuniones terminadas con audio guardado y grabadas hace más de tantos días."""
    return [dict(f) for f in _leer().execute(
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
    return [dict(f) for f in _leer().execute("SELECT id, usuario, nombre, es_admin, creado_en, cambiar_clave FROM usuarios ORDER BY id")]


def usuario_por_nombre(usuario: str) -> dict | None:
    f = _leer().execute("SELECT * FROM usuarios WHERE usuario=?", (usuario,)).fetchone()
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
            _con.execute("UPDATE busqueda SET usuario_id=? WHERE usuario_id IS NULL", (uid,))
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
        _con.execute("DELETE FROM busqueda WHERE usuario_id=?", (usuario_id,))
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
    f = _leer().execute(
        "SELECT u.id, u.usuario, u.nombre, u.es_admin, u.cambiar_clave FROM sesiones s JOIN usuarios u ON u.id = s.usuario_id"
        " WHERE s.token_hash=?", (hashlib.sha256(token.encode()).hexdigest(),)
    ).fetchone()
    return dict(f) if f else None


def cerrar_sesion(token: str) -> None:
    with _lock, _con:
        _con.execute("DELETE FROM sesiones WHERE token_hash=?", (hashlib.sha256(token.encode()).hexdigest(),))
