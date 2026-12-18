"""Puntos clave de una grabación, sacados con el modelo local de Ollama:
tareas (con quién y para cuándo), decisiones, preguntas abiertas, fechas para la agenda,
capítulos por tema, datos de la obra, etiquetas y un título.

Cada punto guarda el segundo de la grabación de donde sale, para tocarlo y escuchar ese momento.
"""
import json
import logging
import re
from datetime import date, datetime

from . import config, db, resumen
from .transcribir import marca, quien

log = logging.getLogger("extraer")

MAX_TROZO = 24_000  # letras por trozo: los modelos chicos sacan mejor los datos de textos acotados
MAX_TROZOS = 6

_TEXTO = {"type": "string"}
_LINEA = {"type": "integer"}
ESQUEMA = {
    "type": "object",
    "properties": {
        "tareas": {"type": "array", "items": {"type": "object", "properties": {
            "que": _TEXTO, "quien": _TEXTO, "cuando": _TEXTO, "fecha": _TEXTO, "linea": _LINEA},
            "required": ["que", "quien", "cuando", "fecha", "linea"]}},
        "decisiones": {"type": "array", "items": {"type": "object", "properties": {"texto": _TEXTO, "linea": _LINEA},
                                                  "required": ["texto", "linea"]}},
        "preguntas": {"type": "array", "items": {"type": "object", "properties": {"texto": _TEXTO, "linea": _LINEA},
                                                 "required": ["texto", "linea"]}},
        "fechas": {"type": "array", "items": {"type": "object", "properties": {
            "que": _TEXTO, "cuando": _TEXTO, "fecha": _TEXTO, "hora": _TEXTO, "linea": _LINEA},
            "required": ["que", "cuando", "fecha", "hora", "linea"]}},
        "capitulos": {"type": "array", "items": {"type": "object", "properties": {"titulo": _TEXTO, "linea": _LINEA},
                                                 "required": ["titulo", "linea"]}},
        "datos": {"type": "object", "properties": {
            "cliente": _TEXTO, "direccion": _TEXTO, "presupuesto": _TEXTO, "precio_acordado": _TEXTO,
            "plazos": _TEXTO, "proxima_visita": _TEXTO,
            "ambientes": {"type": "array", "items": _TEXTO},
            "materiales": {"type": "array", "items": _TEXTO},
            "medidas": {"type": "array", "items": _TEXTO}},
            "required": ["cliente", "direccion", "presupuesto", "precio_acordado", "plazos", "proxima_visita",
                         "ambientes", "materiales", "medidas"]},
    },
    "required": ["tareas", "decisiones", "preguntas", "fechas", "capitulos", "datos"],
}

PROMPT = """Vas a sacar los puntos clave de una grabación de trabajo (casi siempre una visita o reunión con un cliente de remodelación).
Abajo está la transcripción automática. Cada línea empieza con su número entre corchetes, como [12]. Puede tener errores de reconocimiento.
{hablantes}
La grabación se hizo el {dia}.{extra}

Respondé SOLO con JSON, con los textos en español (aunque la grabación esté en inglés), con estas partes:
- "tareas": cosas que alguien quedó en hacer DESPUÉS de la reunión. "que": la tarea en una frase corta que se entienda sola. "quien": el nombre de quien la tiene que hacer, o "" si no queda claro. "cuando": el plazo tal como se dijo ("el martes", "next week"), o "". "fecha": ese plazo como AAAA-MM-DD calculado desde el día de la grabación, o "" si no se dijo o no estás seguro.
- "decisiones": acuerdos ya tomados, con montos, medidas y materiales tal como se dijeron.
- "preguntas": dudas que quedaron abiertas o cosas a confirmar.
- "fechas": citas, visitas, entregas o vencimientos con día concreto. "fecha" en AAAA-MM-DD, "hora" en HH:MM de 24 horas o "".
- "capitulos": los temas grandes de este tramo en el orden en que se hablaron (entre 1 y 5), con "titulo" de 2 a 6 palabras y "linea" donde empieza.
- "datos": "cliente" (nombre del cliente si se dice), "direccion" de la obra, "presupuesto" (lo que el cliente quiere gastar y forma de pago), "precio_acordado" (el precio que quedó cerrado, solo si se cerró uno), "plazos" (inicio, duración o entrega), "proxima_visita" (cuándo se vuelven a ver), "ambientes" (cocina, baño...), "materiales" (con marca, color o modelo) y "medidas" (qué mide cuánto). Dejá "" o [] lo que no se haya dicho.

En cada punto, "linea" es el número de la línea de la transcripción de donde sale.
Reglas: no inventes nada; si algo no está, dejá la lista vacía. No repitas el mismo punto. Frases cortas.

TRANSCRIPCIÓN{tramo}:
{texto}"""

DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre",
         "diciembre"]


def _dia(reunion: dict) -> date:
    texto = reunion.get("grabada_en") or reunion.get("creada_en") or ""
    try:
        return datetime.fromisoformat(texto.replace("Z", "+00:00")).date()
    except ValueError:
        return date.today()


def _dia_en_palabras(d: date) -> str:
    return f"{DIAS[d.weekday()]} {d.day} de {MESES[d.month - 1]} de {d.year} ({d.isoformat()})"


def _lineas(reunion: dict) -> list[str]:
    nombres = reunion.get("hablantes") or {}
    lineas = []
    for i, s in enumerate(reunion["segmentos"]):
        persona = quien(s, nombres)
        lineas.append(f"[{i}] {persona + ': ' if persona else ''}{s['texto']}")
    return lineas


def _trozos(lineas: list[str]) -> list[str]:
    trozos, actual, largo = [], [], 0
    for linea in lineas:
        if largo + len(linea) > MAX_TROZO and actual:
            trozos.append("\n".join(actual))
            actual, largo = [], 0
        actual.append(linea)
        largo += len(linea) + 1
    if actual:
        trozos.append("\n".join(actual))
    if len(trozos) > MAX_TROZOS:  # grabaciones larguísimas: se leen las primeras horas
        log.warning("Grabación muy larga: se sacan puntos de los primeros %s trozos de %s", MAX_TROZOS, len(trozos))
    return trozos[:MAX_TROZOS]


def _extra(reunion: dict) -> str:
    partes = []
    if (reunion.get("notas") or "").strip():
        partes.append("Notas que escribió el usuario (son confiables, tenelas en cuenta):\n" + reunion["notas"].strip()[:3000])
    marcas = reunion.get("marcas") or []
    if marcas:
        partes.append("El usuario marcó estos momentos como importantes:\n" + "\n".join(
            f"- minuto {marca(m['seg'])}" + (f": {m['nota']}" if m.get("nota") else "") for m in marcas[:40]))
    return ("\n\n" + "\n\n".join(partes)) if partes else ""


def _corto(valor, tope: int = 300) -> str:
    return re.sub(r"\s+", " ", str(valor or "")).strip()[:tope]


def _fecha(valor, desde: date) -> str | None:
    """Acepta solo fechas AAAA-MM-DD razonables (no anteriores a la grabación ni a más de 2 años)."""
    try:
        d = date.fromisoformat(str(valor or "").strip()[:10])
    except ValueError:
        return None
    return d.isoformat() if 0 <= (d - desde).days <= 730 else None


def _hora(valor) -> str | None:
    m = re.fullmatch(r"\s*([01]?\d|2[0-3])[:.]([0-5]\d)\s*", str(valor or ""))
    return f"{int(m.group(1)):02}:{m.group(2)}" if m else None


def _nadie(nombre: str) -> bool:
    return nombre.lower() in ("", "nadie", "no queda claro", "no queda claro quién", "desconocido", "n/a", "none", "-")


class _Junta:
    """Va juntando lo que sale de cada trozo, sin repetidos."""

    def __init__(self, reunion: dict):
        self.segmentos = reunion["segmentos"]
        self.desde = _dia(reunion)
        self.puntos: list[dict] = []
        self.capitulos: list[dict] = []
        self.datos: dict = {"cliente": "", "direccion": "", "presupuesto": "", "precio_acordado": "", "plazos": "",
                            "proxima_visita": "", "ambientes": [], "materiales": [], "medidas": []}
        self._vistos: set[tuple[str, str]] = set()

    def _inicio(self, linea) -> float | None:
        try:
            return self.segmentos[int(linea)]["inicio"]
        except (ValueError, TypeError, IndexError):
            return None

    def _agregar(self, tipo: str, texto: str, linea, **otros) -> None:
        clave = (tipo, re.sub(r"\W+", "", texto.lower()))
        if not texto or clave in self._vistos:
            return
        self._vistos.add(clave)
        self.puntos.append({"tipo": tipo, "texto": texto, "inicio": self._inicio(linea), "cita": self._cita(linea), **otros})

    def _cita(self, linea) -> str | None:
        """La frase exacta de la transcripción de donde sale el punto, para poder verificarlo."""
        try:
            return self.segmentos[int(linea)]["texto"][:400]
        except (ValueError, TypeError, IndexError):
            return None

    def sumar(self, crudo: dict) -> None:
        def lista(clave):
            valor = crudo.get(clave)
            return [x for x in valor if isinstance(x, dict)][:25] if isinstance(valor, list) else []

        for t in lista("tareas"):
            nombre = _corto(t.get("quien"), 60)
            self._agregar("tarea", _corto(t.get("que")), t.get("linea"), quien=None if _nadie(nombre) else nombre,
                          cuando=_corto(t.get("cuando"), 80) or None, fecha=_fecha(t.get("fecha"), self.desde))
        for d in lista("decisiones"):
            self._agregar("decision", _corto(d.get("texto")), d.get("linea"))
        for p in lista("preguntas"):
            self._agregar("pregunta", _corto(p.get("texto")), p.get("linea"))
        for f in lista("fechas"):
            fecha = _fecha(f.get("fecha"), self.desde)
            if fecha:  # una "fecha" sin día concreto no sirve para la agenda
                self._agregar("fecha", _corto(f.get("que")), f.get("linea"), cuando=_corto(f.get("cuando"), 80) or None,
                              fecha=fecha, hora=_hora(f.get("hora")))
        for c in lista("capitulos"):
            inicio, titulo = self._inicio(c.get("linea")), _corto(c.get("titulo"), 80)
            if titulo and inicio is not None:
                self.capitulos.append({"inicio": inicio, "titulo": titulo})
        datos = crudo.get("datos") if isinstance(crudo.get("datos"), dict) else {}
        for clave in ("cliente", "direccion", "presupuesto", "precio_acordado", "plazos", "proxima_visita"):
            valor = _corto(datos.get(clave), 400)
            if valor and valor.lower() not in self.datos[clave].lower():
                self.datos[clave] = (self.datos[clave] + "; " + valor).strip("; ")
        for clave in ("ambientes", "materiales", "medidas"):
            for valor in datos.get(clave) if isinstance(datos.get(clave), list) else []:
                valor = _corto(valor, 200)
                if valor and valor.lower() not in {x.lower() for x in self.datos[clave]} and len(self.datos[clave]) < 40:
                    self.datos[clave].append(valor)

    def capitulos_ordenados(self) -> list[dict]:
        salida: list[dict] = []
        for c in sorted(self.capitulos, key=lambda c: c["inicio"]):
            if not salida or c["inicio"] - salida[-1]["inicio"] >= 30:  # dos capítulos pegados son el mismo tema
                salida.append(c)
        return salida[:20]


def extraer(reunion: dict) -> dict:
    """Devuelve {"puntos": [...], "capitulos": [...], "datos": {...}} leyendo la transcripción por trozos."""
    junta = _Junta(reunion)
    trozos = _trozos(_lineas(reunion))
    for n, texto in enumerate(trozos, 1):
        prompt = (PROMPT
                  .replace("{hablantes}", resumen._aviso_hablantes(reunion["segmentos"]))
                  .replace("{dia}", _dia_en_palabras(junta.desde))
                  .replace("{extra}", _extra(reunion))
                  .replace("{tramo}", f" (parte {n} de {len(trozos)})" if len(trozos) > 1 else "")
                  .replace("{texto}", texto))
        crudo = resumen._chat([{"role": "user", "content": prompt}], esquema=ESQUEMA, temperatura=0)
        try:
            datos = json.loads(crudo)
        except json.JSONDecodeError:
            log.warning("El modelo no devolvió JSON válido en el trozo %s de %s", n, reunion["titulo"])
            continue
        if isinstance(datos, dict):
            junta.sumar(datos)
    datos = {k: v for k, v in junta.datos.items() if v}
    return {"puntos": junta.puntos, "capitulos": junta.capitulos_ordenados(), "datos": datos}


# ---- Título y etiquetas -----------------------------------------------------------------------

ESQUEMA_TITULO = {"type": "object", "properties": {"titulo": _TEXTO, "etiquetas": {"type": "array", "items": _TEXTO}},
                  "required": ["titulo", "etiquetas"]}

PROMPT_TITULO = """A partir de estas notas de una reunión, respondé SOLO con JSON:
- "titulo": un título en español de 3 a 8 palabras que la distinga de otras (cliente o lugar y tema), sin fecha ni comillas.
- "etiquetas": de 2 a 5 etiquetas en español, de una o dos palabras, en minúsculas (por ejemplo "cocina", "presupuesto", "baño").{existentes}

NOTAS:
{notas}"""

# Títulos que pone Plaud, el iPhone o el nombre del archivo: fechas, "grabacion-123", "Recording 4", "Nota de voz"...
_GENERICO = re.compile(
    r"^\s*(?:[\d\s:._/\-]+|(?:grabaci[oó]n|recording|rec|audio|nota de voz|nueva grabaci[oó]n|new recording|voice memo|"
    r"memo|nota|subida|whatsapp (?:audio|ptt)|ptt|aud)[\s_\-]*[\w\s:._/\-]*\d[\w\s:._/\-]*|"
    r"(?:grabaci[oó]n|recording|audio|nota de voz|nueva grabaci[oó]n|new recording|voice memo))\s*$", re.IGNORECASE)


def titulo_generico(titulo: str) -> bool:
    return bool(_GENERICO.match(titulo or ""))


def titulo_y_etiquetas(notas: str, existentes: list[str]) -> tuple[str | None, list[str]]:
    usadas = ("\nSi alguna de estas etiquetas ya usadas sirve, preferila: " + ", ".join(existentes[:40]) + ".") if existentes else ""
    crudo = resumen._chat(
        [{"role": "user", "content": PROMPT_TITULO.replace("{existentes}", usadas).replace("{notas}", notas[:12_000])}],
        esquema=ESQUEMA_TITULO, temperatura=0)
    try:
        datos = json.loads(crudo)
    except json.JSONDecodeError:
        return None, []
    titulo = _corto(datos.get("titulo") if isinstance(datos, dict) else "", 90).strip(' "\'.') or None
    etiquetas: list[str] = []
    for e in (datos.get("etiquetas") if isinstance(datos, dict) and isinstance(datos.get("etiquetas"), list) else []):
        e = _corto(e, 30).lower().strip("#. ")
        if e and e not in etiquetas:
            etiquetas.append(e)
    return titulo, etiquetas[:5]


def etiquetas_usadas(usuario_id: int) -> list[str]:
    cuenta: dict[str, int] = {}
    for r in db.listar(usuario_id, limite=500):
        for e in r["etiquetas"]:
            cuenta[e] = cuenta.get(e, 0) + 1
    return sorted(cuenta, key=lambda e: -cuenta[e])


def procesar(id_: int) -> None:
    """Saca y guarda los puntos clave de una reunión ya transcrita. Si falla, la reunión queda igual de usable."""
    d = db.obtener(id_)
    if not d or d["estado"] == "borrada" or not d["segmentos"]:
        return
    try:
        resultado = extraer(d)
        campos: dict = {"capitulos": resultado["capitulos"], "datos": resultado["datos"], "puntos_estado": "listo"}
        if d.get("resumen"):
            titulo, etiquetas = titulo_y_etiquetas(d["resumen"], etiquetas_usadas(d["usuario_id"]))
            campos["etiquetas"] = etiquetas
            if titulo and titulo_generico(d["titulo"]):
                campos["titulo"] = titulo
        actual = db.obtener(id_)
        if not actual or actual["estado"] == "borrada":
            return
        if "titulo" in campos and actual["titulo"] != d["titulo"]:  # lo renombraron mientras tanto
            del campos["titulo"]
        db.reemplazar_puntos(id_, d["usuario_id"], resultado["puntos"])
        db.actualizar(id_, **campos)
    except Exception:
        log.exception("No se pudieron sacar los puntos clave de %s", d["titulo"])
        db.actualizar(id_, puntos_estado="error")
