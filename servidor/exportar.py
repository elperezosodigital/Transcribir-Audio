"""Exportar una reunión a Markdown, texto, Word (.docx) o PDF."""
import io
import re
from pathlib import Path

from .transcribir import como_texto, marca, quien

FORMATOS = {
    "md": ("text/markdown; charset=utf-8", "md"),
    "txt": ("text/plain; charset=utf-8", "txt"),
    "docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", "docx"),
    "pdf": ("application/pdf", "pdf"),
}


def _mapa_como_lista(nodo: dict | None, nivel: int = 0) -> list[str]:
    if not nodo:
        return []
    lineas = [] if nivel == 0 else [f"{'  ' * (nivel - 1)}- {nodo['texto']}"]
    for h in nodo.get("hijos", []):
        lineas += _mapa_como_lista(h, nivel + 1)
    return lineas


def _datos(d: dict) -> list[str]:
    datos = []
    if d.get("grabada_en"):
        datos.append(f"Fecha: {d['grabada_en'][:16].replace('T', ' ')}")
    if d.get("duracion_seg"):
        datos.append(f"Duración: {marca(d['duracion_seg'])}")
    personas = sorted({quien(s, d.get("hablantes")) for s in d["segmentos"] if s.get("hablante") is not None})
    if personas:
        datos.append("Participantes: " + ", ".join(personas))
    return datos


def markdown(d: dict, incluir: set[str]) -> str:
    partes = [f"# {d['titulo']}"]
    if datos := _datos(d):
        partes.append("  \n".join(datos))
    if "resumen" in incluir and d.get("resumen"):
        partes.append(d["resumen"])
    if "mapa" in incluir and d.get("mapa"):
        partes.append(f"## Mapa mental: {d['mapa']['texto']}\n\n" + "\n".join(_mapa_como_lista(d["mapa"])))
    if "transcripcion" in incluir and d["segmentos"]:
        partes.append("## Transcripción\n\n" + como_texto(d["segmentos"], d.get("hablantes")).replace("\n", "\n\n"))
    return "\n\n".join(partes) + "\n"


def texto(d: dict, incluir: set[str]) -> str:
    """Igual que Markdown pero sin # ni ** (para pegar en WhatsApp, mail, etc.)."""
    md = markdown(d, incluir)
    md = re.sub(r"^#+\s*", "", md, flags=re.M)
    return md.replace("**", "")


# Caracteres de control (y mitades sueltas de emoji) que Word y PDF no aceptan y hacían fallar la exportación
_INVALIDOS = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff\ufffe\uffff]")


def _lineas(md: str):
    """Parte el Markdown simple que genera el server en (tipo, nivel, texto)."""
    for linea in _INVALIDOS.sub("", md).split("\n"):
        crudo = linea.rstrip()
        if not crudo.strip():
            continue
        if m := re.match(r"^(#{1,3})\s+(.*)", crudo):
            yield "titulo", len(m.group(1)), m.group(2)
        elif m := re.match(r"^(\s*)[-*]\s+(.*)", crudo):
            yield "vineta", len(m.group(1)) // 2, m.group(2)
        else:
            yield "parrafo", 0, crudo.strip()


def _trozos(texto: str):
    """Separa **negritas**: [(texto, es_negrita)]."""
    for i, t in enumerate(re.split(r"\*\*", texto)):
        if t:
            yield t, i % 2 == 1


def docx(d: dict, incluir: set[str]) -> bytes:
    from docx import Document
    from docx.shared import Pt

    doc = Document()
    doc.styles["Normal"].font.name = "Calibri"
    doc.styles["Normal"].font.size = Pt(11)
    for tipo, nivel, t in _lineas(markdown(d, incluir)):
        if tipo == "titulo":
            doc.add_heading(t.replace("**", ""), level=nivel - 1 if nivel > 1 else 0)
            continue
        if tipo == "vineta":
            p = doc.add_paragraph(style="List Bullet 2" if nivel else "List Bullet")
        else:
            p = doc.add_paragraph()
        for trozo, negrita in _trozos(t):
            p.add_run(trozo).bold = negrita
    salida = io.BytesIO()
    doc.save(salida)
    return salida.getvalue()


_REEMPLAZOS = str.maketrans({"“": '"', "”": '"', "‘": "'", "’": "'", "–": "-", "—": "-", "…": "...", "•": "-",
                             "\u00a0": " "})


def _latin1(t: str) -> str:
    """Las letras de PDF que vienen con fpdf2 solo tienen latín-1 (alcanza para español e inglés)."""
    return t.translate(_REEMPLAZOS).encode("latin-1", "replace").decode("latin-1")


# Si el server tiene Arial (Windows) o DejaVu (Linux), se usa y salen todas las letras;
# si no, se usa Helvetica, que solo tiene latín-1.
_FUENTES = [
    (Path("C:/Windows/Fonts/arial.ttf"), Path("C:/Windows/Fonts/arialbd.ttf")),
    (Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"), Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")),
]


def _fuente(doc) -> tuple[str, bool]:
    for normal, negrita in _FUENTES:
        if normal.exists() and negrita.exists():
            doc.add_font("Texto", "", str(normal))
            doc.add_font("Texto", "B", str(negrita))
            return "Texto", True
    return "Helvetica", False


def pdf(d: dict, incluir: set[str]) -> bytes:
    from fpdf import FPDF

    doc = FPDF(format="A4")
    letra, unicode_ = _fuente(doc)
    doc.set_margins(18, 16, 18)
    doc.set_auto_page_break(True, 16)
    doc.add_page()
    tamanos = {1: 18, 2: 14, 3: 12}
    for tipo, nivel, t in _lineas(markdown(d, incluir)):
        t = t if unicode_ else _latin1(t)
        doc.set_x(doc.l_margin)
        if tipo == "titulo":
            doc.ln(3 if nivel > 1 else 0)
            doc.set_font(letra, "B", tamanos[nivel])
            doc.multi_cell(0, tamanos[nivel] * 0.5, t.replace("**", ""))
            doc.ln(1)
            continue
        doc.set_font(letra, "", 10.5)
        if tipo == "vineta":
            sangria = 4 + nivel * 6
            doc.set_x(doc.l_margin + sangria)
            doc.multi_cell(0, 5.5, "- " + t, markdown=True)
        else:
            doc.multi_cell(0, 5.5, t, markdown=True)
        doc.ln(1)
    return bytes(doc.output())


def exportar(d: dict, formato: str, incluir: set[str]) -> bytes:
    if formato == "md":
        return markdown(d, incluir).encode()
    if formato == "txt":
        return texto(d, incluir).encode()
    if formato == "docx":
        return docx(d, incluir)
    if formato == "pdf":
        return pdf(d, incluir)
    raise ValueError(formato)


def nombre_archivo(titulo: str, extension: str) -> str:
    limpio = re.sub(r"[^\w\- ]", "", titulo).strip()[:80] or "reunion"
    return f"{limpio}.{extension}"
