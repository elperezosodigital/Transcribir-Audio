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
                num_threads=config.HILOS,  # sin esto usa un solo núcleo y tarda varias veces más
            ),
            embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(embedding), num_threads=config.HILOS),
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



# ---- Recordar las voces de siempre -----------------------------------------------------------
# De cada persona que aparece en una grabación se guarda una "huella de voz" (un vector de números).
# Cuando le ponés nombre a esa voz en la app, el server la recuerda, y en las grabaciones siguientes
# reconoce sola a esa persona si la voz se parece lo suficiente.

MAX_SEGUNDOS_HUELLA = 60  # con un minuto de voz alcanza; más solo hace más lento el cálculo


def huellas(audio: np.ndarray, turnos_: list[tuple[float, float, int]]) -> dict[str, list[float]]:
    """Una huella de voz por hablante: {"0": [...], "1": [...]}."""
    import sherpa_onnx

    _, embedding = _modelos()
    extractor = sherpa_onnx.SpeakerEmbeddingExtractor(
        sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(embedding), num_threads=config.HILOS))
    por_hablante: dict[int, list[np.ndarray]] = {}
    segundos: dict[int, float] = {}
    for inicio, fin, quien in turnos_:
        if fin - inicio < 1.0 or segundos.get(quien, 0) >= MAX_SEGUNDOS_HUELLA:
            continue  # los turnos muy cortos suelen mezclar voces
        por_hablante.setdefault(quien, []).append(audio[int(inicio * 16000):int(fin * 16000)])
        segundos[quien] = segundos.get(quien, 0) + fin - inicio
    salida = {}
    for quien, partes in por_hablante.items():
        if segundos[quien] < 3:  # muy poca voz para una huella confiable
            continue
        stream = extractor.create_stream()
        stream.accept_waveform(sample_rate=16000, waveform=np.concatenate(partes).astype(np.float32))
        stream.input_finished()
        vector = np.array(extractor.compute(stream), dtype=np.float32)
        salida[str(quien)] = [round(float(x), 5) for x in vector / (np.linalg.norm(vector) or 1)]
    return salida


def _normal(v) -> np.ndarray:
    v = np.asarray(v, dtype=np.float32)
    return v / (np.linalg.norm(v) or 1)


def reconocer(huellas_: dict[str, list[float]], conocidas: list[dict], umbral: float) -> dict[str, str]:
    """Pone nombre a las voces que se parecen a una ya conocida: {"0": "Hernán"}.
    conocidas: [{"nombre": "Hernán", "vector": [...]}]. Cada nombre se usa una sola vez por grabación."""
    pares = []
    for clave, vector in huellas_.items():
        for c in conocidas:
            similitud = float(_normal(vector) @ _normal(c["vector"]))
            if similitud >= umbral:
                pares.append((similitud, clave, c["nombre"]))
    nombres: dict[str, str] = {}
    for _, clave, nombre in sorted(pares, reverse=True):
        if clave not in nombres and nombre not in nombres.values():
            nombres[clave] = nombre
    return nombres


def promediar(anterior: list[float] | None, veces: int, nuevo: list[float]) -> list[float]:
    """Suma una muestra más a la huella guardada de una persona (promedio de todas las muestras)."""
    if not anterior:
        return [round(float(x), 5) for x in _normal(nuevo)]
    mezcla = _normal(anterior) * veces + _normal(nuevo)
    return [round(float(x), 5) for x in _normal(mezcla)]
