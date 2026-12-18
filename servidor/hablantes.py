"""Separar quién habla (diarización) con sherpa-onnx: corre en CPU, sin GPU ni cuentas.

La primera vez baja dos modelos chicos (unos 45 MB) de las publicaciones oficiales de sherpa-onnx
en GitHub y los guarda en datos/modelos.
"""
import logging
import tarfile
import threading
from pathlib import Path

import httpx
import numpy as np

from . import config

log = logging.getLogger("hablantes")

_BASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download"
_SEGMENTACION = "sherpa-onnx-pyannote-segmentation-3-0"
_URL_SEGMENTACION = f"{_BASE}/speaker-segmentation-models/{_SEGMENTACION}.tar.bz2"
_EMBEDDING = "nemo_en_titanet_small.onnx"  # entrenado en inglés, que es el idioma de las reuniones
_URL_EMBEDDING = f"{_BASE}/speaker-recongition-models/{_EMBEDDING}"

_lock = threading.Lock()


def _bajar(url: str, destino: Path) -> None:
    temporal = destino.with_name(destino.name + ".part")
    log.info("Bajando %s", url)
    with httpx.stream("GET", url, follow_redirects=True, timeout=600) as r:
        r.raise_for_status()
        with open(temporal, "wb") as f:
            for parte in r.iter_bytes(1 << 20):
                f.write(parte)
    temporal.replace(destino)


def _modelos() -> tuple[Path, Path]:
    carpeta = config.DATOS / "modelos"
    carpeta.mkdir(parents=True, exist_ok=True)
    segmentacion = carpeta / _SEGMENTACION / "model.onnx"
    if not segmentacion.exists():
        paquete = carpeta / f"{_SEGMENTACION}.tar.bz2"
        _bajar(_URL_SEGMENTACION, paquete)
        with tarfile.open(paquete) as t:
            t.extractall(carpeta, filter="data")
        paquete.unlink(missing_ok=True)
    embedding = carpeta / _EMBEDDING
    if not embedding.exists():
        _bajar(_URL_EMBEDDING, embedding)
    return segmentacion, embedding


def turnos(audio: np.ndarray, personas: int | None = None) -> list[tuple[float, float, int]]:
    """Devuelve [(inicio, fin, hablante)] con hablantes numerados desde 0 en orden de aparición.

    audio: float32 mono a 16 kHz. personas: cuántas personas hablan, o None para que lo adivine.
    """
    import sherpa_onnx

    with _lock:
        segmentacion, embedding = _modelos()
        cfg = sherpa_onnx.OfflineSpeakerDiarizationConfig(
            segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
                pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(model=str(segmentacion)),
            ),
            embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(embedding)),
            clustering=sherpa_onnx.FastClusteringConfig(
                num_clusters=personas or -1, threshold=config.UMBRAL_HABLANTES,
            ),
            min_duration_on=0.3,
            min_duration_off=0.5,
        )
        if not cfg.validate():
            raise RuntimeError("La configuración para separar hablantes no es válida")
        resultado = sherpa_onnx.OfflineSpeakerDiarization(cfg).process(audio).sort_by_start_time()

    # Renumera para que la primera voz que aparece sea la 0, la segunda la 1, etc.
    orden: dict[int, int] = {}
    salida = []
    for r in resultado:
        orden.setdefault(r.speaker, len(orden))
        salida.append((float(r.start), float(r.end), orden[r.speaker]))
    return salida


def asignar(segmentos: list[dict], turnos_: list[tuple[float, float, int]]) -> list[dict]:
    """Le pone a cada frase de Whisper el hablante que más tiempo habla durante esa frase."""
    if not turnos_:
        return segmentos
    for s in segmentos:
        tiempos: dict[int, float] = {}
        for inicio, fin, quien in turnos_:
            if fin <= s["inicio"]:
                continue
            if inicio >= s["fin"]:
                break
            tiempos[quien] = tiempos.get(quien, 0.0) + min(fin, s["fin"]) - max(inicio, s["inicio"])
        if tiempos:
            s["hablante"] = max(tiempos, key=tiempos.get)
        else:  # frase en un silencio según el separador: se le da el turno más cercano
            medio = (s["inicio"] + s["fin"]) / 2
            s["hablante"] = min(turnos_, key=lambda t: min(abs(t[0] - medio), abs(t[1] - medio)))[2]
    return segmentos

