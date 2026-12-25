"""Pruebas de la separación de voces, con voces inventadas (no bajan modelos ni necesitan audio)."""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("DATOS", tempfile.mkdtemp())
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np  # noqa: E402
import pytest  # noqa: E402

from servidor import hablantes  # noqa: E402


def reunion(turnos_por_persona, ruido=0.9, semilla=1):
    """Turnos de varias personas, mezclados. Con este ruido, dos turnos de la misma persona se parecen ~0.55."""
    azar = np.random.RandomState(semilla)
    dim = 256
    vectores, quien = [], []
    for p, cantidad in enumerate(turnos_por_persona):
        base = azar.randn(dim)
        base /= np.linalg.norm(base)
        for _ in range(cantidad):
            v = base + ruido * azar.randn(dim) / np.sqrt(dim)
            vectores.append(v / np.linalg.norm(v))
            quien.append(p)
    orden = azar.permutation(len(quien))
    segundos = azar.uniform(0.5, 8, len(quien))
    return np.array(vectores, np.float32)[orden], segundos, np.array(quien)[orden]


def acierto(grupos, quien):
    return sum(np.bincount(quien[grupos == g]).max() for g in np.unique(grupos)) / len(quien)


@pytest.mark.parametrize("turnos", [[300], [300, 200], [250, 250, 60], [300, 280, 90, 80, 40]])
def test_descubre_cuantas_personas_hay(turnos):
    vectores, segundos, quien = reunion(turnos)
    grupos = hablantes.agrupar(vectores, segundos)
    assert len(set(grupos)) == len(turnos)
    assert acierto(grupos, quien) > 0.97


def test_respeta_la_cantidad_pedida():
    vectores, segundos, _ = reunion([200, 150, 100])
    for personas in (1, 2, 3, 4):
        assert len(set(hablantes.agrupar(vectores, segundos, personas))) == personas


def test_siempre_da_lo_mismo():
    vectores, segundos, _ = reunion([200, 150, 100])
    assert (hablantes.agrupar(vectores, segundos) == hablantes.agrupar(vectores, segundos)).all()


@pytest.mark.parametrize("cantidad", [1, 2, 7])
@pytest.mark.parametrize("personas", [None, 1, 2, 5])
def test_grabaciones_de_pocos_turnos_no_fallan(cantidad, personas):
    vectores, segundos, _ = reunion([cantidad])
    assert len(hablantes.agrupar(vectores, segundos, personas)) == cantidad


def test_grabacion_larguisima_usa_una_parte(monkeypatch):
    monkeypatch.setattr(hablantes, "MAX_TURNOS", 200)
    vectores, segundos, quien = reunion([400, 300])
    grupos = hablantes.agrupar(vectores, segundos)
    assert len(grupos) == 700 and len(set(grupos)) == 2 and acierto(grupos, quien) > 0.97
