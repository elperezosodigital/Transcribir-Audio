"""Transcriptor: transcribe audios con Whisper y saca resumen y notas de reunión.

Uso:
    python transcriptor.py audio.ogg [otro.mp3 ...]     # transcribe archivos puntuales
    python transcriptor.py --vigilar CARPETA            # transcribe cada audio nuevo que caiga en CARPETA

Opciones útiles:
    --salida CARPETA     dónde dejar los resultados (por defecto ./salida)
    --modelo NOMBRE      modelo de Whisper: tiny, base, small, medium, large-v3, turbo (por defecto small)
    --idioma es|en|...   fuerza el idioma (por defecto lo detecta solo)
    --sin-resumen        solo transcribe, sin llamar a Claude

Para el resumen y las notas hace falta la variable de entorno ANTHROPIC_API_KEY.
"""
import argparse
import json
import os
import subprocess
import sys
import time
from datetime import timedelta
from pathlib import Path

import numpy as np

EXTENSIONES = {".ogg", ".opus", ".mp3", ".m4a", ".wav", ".aac", ".flac", ".wma", ".webm", ".mp4", ".amr", ".3gp"}
MODELO_CLAUDE = os.environ.get("TRANSCRIPTOR_MODELO_CLAUDE", "claude-sonnet-5-5")

PROMPT_NOTAS = """Sos un asistente que prepara notas de reuniones con clientes.
Abajo está la transcripción automática de una reunión (puede tener errores de reconocimiento y no dice quién habla).
Escribí en español, en Markdown, con exactamente estas secciones:

## Resumen
Un párrafo de 4 a 6 oraciones: de qué se trató, con quién y en qué quedaron.

## Temas tratados
Viñetas cortas, en el orden en que salieron.

## Decisiones y acuerdos
Viñetas. Incluí montos, fechas y medidas tal como se dijeron. Si no hubo, escribí "Ninguna clara".

## Tareas pendientes
Viñetas con formato "**Quién** — qué — para cuándo" (poné "sin fecha" o "no queda claro quién" si no se dijo).

## Dudas o puntos a confirmar
Cosas que quedaron abiertas o que la transcripción no deja claras.

No inventes nada que no esté en la transcripción.

TRANSCRIPCIÓN:
"""


def cargar_audio(ruta: Path) -> np.ndarray:
    """Decodifica cualquier formato con ffmpeg a 16 kHz mono."""
    proc = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(ruta), "-f", "s16le", "-ac", "1", "-ar", "16000", "-"],
        capture_output=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg no pudo leer {ruta.name}: {proc.stderr.decode(errors='ignore')}")
    return np.frombuffer(proc.stdout, np.int16).astype(np.float32) / 32768.0


def marca(seg: float, srt: bool = False) -> str:
    td = timedelta(seconds=seg)
    h, resto = divmod(int(td.total_seconds()), 3600)
    m, s = divmod(resto, 60)
    if srt:
        ms = int((seg - int(seg)) * 1000)
        return f"{h:02}:{m:02}:{s:02},{ms:03}"
    return f"{h:02}:{m:02}:{s:02}" if h else f"{m:02}:{s:02}"


class Transcriptor:
    def __init__(self, modelo: str, idioma: str | None, salida: Path, resumen: bool):
        from faster_whisper import WhisperModel

        dispositivo = "cuda" if _hay_cuda() else "cpu"
        tipo = "float16" if dispositivo == "cuda" else "int8"
        print(f"Cargando Whisper '{modelo}' en {dispositivo}...")
        self.modelo = WhisperModel(modelo, device=dispositivo, compute_type=tipo)
        self.nombre_modelo = modelo
        self.idioma = idioma
        self.salida = salida
        self.resumen = resumen and bool(os.environ.get("ANTHROPIC_API_KEY"))
        if resumen and not self.resumen:
            print("Aviso: no hay ANTHROPIC_API_KEY, se hace solo la transcripción.")

    def procesar(self, ruta: Path) -> Path:
        inicio = time.time()
        carpeta = self.salida / ruta.stem.strip(". ")
        carpeta.mkdir(parents=True, exist_ok=True)
        print(f"Transcribiendo {ruta.name}...")

        segmentos, info = self.modelo.transcribe(
            cargar_audio(ruta),
            language=self.idioma,
            vad_filter=True,
            beam_size=5,
            # evita que Whisper se quede "pegado" repitiendo una frase (p. ej. "Hello." 50 veces)
            condition_on_previous_text=False,
        )
        lineas, srt = [], []
        anterior, repetidas, i = None, 0, 0
        for s in segmentos:
            texto = s.text.strip()
            if not texto:
                continue
            repetidas = repetidas + 1 if texto == anterior else 0
            anterior = texto
            if repetidas >= 2:  # la misma frase 3 veces seguidas o más es casi siempre un error
                continue
            i += 1
            lineas.append(f"[{marca(s.start)}] {texto}")
            srt.append(f"{i}\n{marca(s.start, True)} --> {marca(s.end, True)}\n{texto}\n")
            print(f"  [{marca(s.start)}] {texto}", flush=True)

        transcripcion = "\n".join(lineas)
        (carpeta / "transcripcion.txt").write_text(transcripcion, encoding="utf-8")
        (carpeta / "subtitulos.srt").write_text("\n".join(srt), encoding="utf-8")
        datos = {
            "archivo": ruta.name,
            "idioma": info.language,
            "duracion_seg": round(info.duration),
            "modelo": self.nombre_modelo,
        }

        if self.resumen:
            print("Generando resumen y notas con Claude...")
            notas = generar_notas(transcripcion)
            (carpeta / "notas.md").write_text(notas, encoding="utf-8")
            guardar_docx(carpeta / "notas.docx", ruta.name, info, notas, transcripcion)

        datos["segundos_proceso"] = round(time.time() - inicio)
        (carpeta / "info.json").write_text(json.dumps(datos, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Listo en {datos['segundos_proceso']} s -> {carpeta}")
        return carpeta


def _hay_cuda() -> bool:
    try:
        import ctranslate2

        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


def generar_notas(transcripcion: str) -> str:
    import anthropic

    cliente = anthropic.Anthropic()
    resp = cliente.messages.create(
        model=MODELO_CLAUDE,
        max_tokens=4000,
        messages=[{"role": "user", "content": PROMPT_NOTAS + transcripcion}],
    )
    return "".join(b.text for b in resp.content if b.type == "text")


def guardar_docx(destino: Path, nombre: str, info, notas_md: str, transcripcion: str) -> None:
    from docx import Document

    doc = Document()
    doc.add_heading(f"Reunión: {Path(nombre).stem}", 0)
    doc.add_paragraph(f"Duración: {marca(info.duration)}   ·   Idioma detectado: {info.language}")
    for linea in notas_md.splitlines():
        linea = linea.rstrip()
        if linea.startswith("## "):
            doc.add_heading(linea[3:], 1)
        elif linea.startswith(("- ", "* ")):
            _parrafo_con_negrita(doc.add_paragraph(style="List Bullet"), linea[2:])
        elif linea:
            _parrafo_con_negrita(doc.add_paragraph(), linea)
    doc.add_page_break()
    doc.add_heading("Transcripción completa", 1)
    for linea in transcripcion.splitlines():
        doc.add_paragraph(linea)
    doc.save(destino)


def _parrafo_con_negrita(p, texto: str) -> None:
    for i, trozo in enumerate(texto.split("**")):
        if trozo:
            p.add_run(trozo).bold = i % 2 == 1


def vigilar(carpeta: Path, t: Transcriptor, cada: int = 30) -> None:
    """Revisa la carpeta cada `cada` segundos y procesa los audios que no tengan resultado."""
    hechos_archivo = t.salida / ".procesados.json"
    hechos = set(json.loads(hechos_archivo.read_text())) if hechos_archivo.exists() else set()
    print(f"Vigilando {carpeta} (Ctrl+C para salir)...")
    while True:
        for ruta in sorted(carpeta.rglob("*")):
            if ruta.suffix.lower() not in EXTENSIONES or str(ruta) in hechos:
                continue
            if not _termino_de_copiarse(ruta):
                continue
            try:
                t.procesar(ruta)
            except Exception as e:  # un audio roto no debe frenar a los demás
                print(f"Error con {ruta.name}: {e}", file=sys.stderr)
            hechos.add(str(ruta))
            hechos_archivo.write_text(json.dumps(sorted(hechos), ensure_ascii=False))
        time.sleep(cada)


def _termino_de_copiarse(ruta: Path, espera: float = 5) -> bool:
    antes = ruta.stat().st_size
    time.sleep(espera)
    return ruta.stat().st_size == antes and antes > 0


def main() -> None:
    p = argparse.ArgumentParser(description="Transcribe audios y saca notas de reunión.")
    p.add_argument("audios", nargs="*", type=Path)
    p.add_argument("--vigilar", type=Path, metavar="CARPETA")
    p.add_argument("--salida", type=Path, default=Path("salida"))
    p.add_argument("--modelo", default=os.environ.get("TRANSCRIPTOR_MODELO", "small"))
    p.add_argument("--idioma", default=None)
    p.add_argument("--sin-resumen", action="store_true")
    a = p.parse_args()
    if not a.audios and not a.vigilar:
        p.error("pasá uno o más audios, o --vigilar CARPETA")

    t = Transcriptor(a.modelo, a.idioma, a.salida, resumen=not a.sin_resumen)
    for ruta in a.audios:
        t.procesar(ruta)
    if a.vigilar:
        vigilar(a.vigilar, t)


if __name__ == "__main__":
    main()
