"""Motor de transcripción con Whisper (faster-whisper). Corre en CPU o en tarjeta NVIDIA si hay."""
import gc
import logging
import subprocess
import threading
from pathlib import Path

import numpy as np

from . import config

log = logging.getLogger("transcribir")
_modelo = None
_lock = threading.Lock()


def _hay_cuda() -> bool:
    try:
        import ctranslate2

        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


def modelo():
    global _modelo
    with _lock:
        if _modelo is None:
            from faster_whisper import WhisperModel

            cuda = _hay_cuda()
            _modelo = WhisperModel(
                config.MODELO_WHISPER,
                device="cuda" if cuda else "cpu",
                compute_type="float16" if cuda else "int8",
                cpu_threads=config.HILOS,  # sin esto usa 4 núcleos aunque la máquina tenga más
            )
        return _modelo


def liberar() -> None:
    """Suelta el modelo de Whisper. medium y large-v3 ocupan varios GB, y el resumen con Ollama necesita esa
    memoria enseguida; volver a cargarlo para la próxima grabación tarda segundos."""
    global _modelo
    with _lock:
        _modelo = None
    gc.collect()


def _filtros() -> list[str]:
    """Limpieza previa: corta los graves (golpes, aire acondicionado) y empareja el volumen.
    Quitar ruido es opcional: con audio bueno, filtrar de más empeora la transcripción."""
    filtros = []
    if config.LIMPIAR_AUDIO:
        filtros += ["highpass=f=80", "loudnorm=I=-16:TP=-1.5:LRA=11"]
    if config.QUITAR_RUIDO:
        filtros.insert(0, "afftdn=nr=12:nf=-25")
    return ["-af", ",".join(filtros)] if filtros else []


def cargar_audio(ruta: Path) -> np.ndarray:
    """Decodifica cualquier formato con ffmpeg a 16 kHz mono."""
    proc = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-i", str(ruta), *_filtros(), "-f", "s16le", "-ac", "1", "-ar", "16000", "-"],
        capture_output=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg no pudo leer {ruta.name}: {proc.stderr.decode(errors='ignore')[:500]}")
    return np.frombuffer(proc.stdout, np.int16).astype(np.float32) / 32768.0


def transcribir(ruta: Path, personas: int | None = None, idioma: str | None = None,
                palabras: str | None = None, huellas: dict | None = None) -> tuple[list[dict], str, float]:
    """Devuelve (segmentos, idioma, duración en segundos).

    idioma: "es", "en"... para forzarlo en esta grabación (si no, el del .env o lo detecta solo).
    palabras: nombres, marcas y términos propios separados por coma, para que Whisper los escriba bien.

    Si está activo, además separa quién habla: cada segmento lleva "hablante" (0, 1, 2...).
    personas: cuántas personas hablan, o None para adivinarlo.
    """
    audio = cargar_audio(ruta)
    motor, extra = modelo(), {}
    if config.WHISPER_RAPIDO:
        from faster_whisper import BatchedInferencePipeline

        # Transcribe varios pedazos a la vez: tarda la mitad, pero puede saltearse alguna frase
        motor, extra = BatchedInferencePipeline(motor), {"batch_size": 8, "without_timestamps": False}
    segmentos, info = motor.transcribe(
        audio,
        **extra,
        language=idioma or config.IDIOMA,
        hotwords=palabras or None,
        vad_filter=True,
        beam_size=5,
        # evita que Whisper se quede "pegado" repitiendo una frase (p. ej. "Hello." 50 veces)
        condition_on_previous_text=False,
    )
    resultado, anterior, repetidas = [], None, 0
    for s in segmentos:
        texto = s.text.strip()
        if not texto:
            continue
        repetidas = repetidas + 1 if texto == anterior else 0
        anterior = texto
        if repetidas >= 2:  # la misma frase 3 veces seguidas o más es casi siempre un error
            continue
        resultado.append({"inicio": round(s.start, 2), "fin": round(s.end, 2), "texto": texto})
    if config.HABLANTES_ACTIVO and resultado:
        from . import hablantes

        try:
            turnos_ = hablantes.turnos(audio, personas)
            resultado = hablantes.asignar(resultado, turnos_)
            if huellas is not None and config.RECORDAR_VOCES:
                try:  # la huella de cada voz, para reconocer a la gente de siempre
                    huellas.update(hablantes.huellas(audio, turnos_))
                except Exception:
                    log.exception("No se pudieron calcular las huellas de voz de %s", ruta.name)
        except Exception:  # si falla, la transcripción sirve igual, sin hablantes
            log.exception("No se pudo separar quién habla en %s", ruta.name)
    return resultado, info.language, info.duration


def marca(seg: float) -> str:
    h, resto = divmod(int(seg), 3600)
    m, s = divmod(resto, 60)
    return f"{h:02}:{m:02}:{s:02}" if h else f"{m:02}:{s:02}"


def quien(s: dict, nombres: dict | None = None) -> str | None:
    """'Kamal' o 'Persona 1' según el hablante de la frase; None si no se separaron hablantes."""
    h = s.get("hablante")
    if h is None:
        return None
    return (nombres or {}).get(str(h)) or f"Persona {h + 1}"


def como_texto(segmentos: list[dict], nombres: dict | None = None) -> str:
    """Una línea por frase; si hay hablantes, junta las frases seguidas de la misma persona."""
    if not any("hablante" in s for s in segmentos):
        return "\n".join(f"[{marca(s['inicio'])}] {s['texto']}" for s in segmentos)
    lineas: list[str] = []
    anterior = object()
    for s in segmentos:
        if s.get("hablante") == anterior:
            lineas[-1] += " " + s["texto"]
        else:
            lineas.append(f"[{marca(s['inicio'])}] {quien(s, nombres)}: {s['texto']}")
            anterior = s.get("hablante")
    return "\n".join(lineas)


def como_srt(segmentos: list[dict], nombres: dict | None = None) -> str:
    def t(seg: float) -> str:
        ms = int(round((seg - int(seg)) * 1000))
        h, resto = divmod(int(seg), 3600)
        m, s = divmod(resto, 60)
        return f"{h:02}:{m:02}:{s:02},{ms:03}"

    return "\n".join(
        f"{i}\n{t(s['inicio'])} --> {t(s['fin'])}\n"
        + (f"{quien(s, nombres)}: " if s.get("hablante") is not None else "") + f"{s['texto']}\n"
        for i, s in enumerate(segmentos, 1)
    )


if __name__ == "__main__":
    # Uso suelto: python -m servidor.transcribir audio.m4a
    import sys

    for archivo in sys.argv[1:]:
        segs, idioma, dur = transcribir(Path(archivo))
        print(f"# {archivo} ({idioma}, {marca(dur)})")
        print(como_texto(segs))
