"""Puerta 8443 de Tailscale (27-dic-2026): la raíz es de Vigilancia; Transcribir va en :8443 y no toca nada más."""
import os
import tempfile

os.environ.setdefault("DATOS", tempfile.mkdtemp(prefix="transcribir-pruebas-"))

from servidor import vigilante  # noqa: E402

VIGILANCIA_EN_LA_RAIZ = {
    "TCP": {"443": {"HTTPS": True}},
    "Web": {"server-demo.tail.ts.net:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:8971"},
                                                          "/avisos": {"Proxy": "http://127.0.0.1:5010"}}}},
}


def test_sin_la_puerta_8443_no_esta_lista():
    assert not vigilante.tailscale_puerta_lista(VIGILANCIA_EN_LA_RAIZ, "8443", 8750)
    assert not vigilante.tailscale_puerta_lista({}, "8443", 8750)


def test_transcribir_en_la_raiz_no_cuenta_como_8443():
    raiz = {"Web": {"x.ts.net:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:8750"}}}}}
    assert not vigilante.tailscale_puerta_lista(raiz, "8443", 8750)


def test_8443_hacia_transcribir_esta_lista():
    con = dict(VIGILANCIA_EN_LA_RAIZ)
    con["Web"] = {**con["Web"], "server-demo.tail.ts.net:8443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:8750"}}}}
    assert vigilante.tailscale_puerta_lista(con, "8443", 8750)


def test_8443_hacia_otro_programa_no_cuenta():
    otro = {"Web": {"x.ts.net:8443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:9999"}}}}}
    assert not vigilante.tailscale_puerta_lista(otro, "8443", 8750)


def test_fuera_de_windows_no_hace_nada(monkeypatch):
    llamado = []
    monkeypatch.setattr(vigilante.subprocess, "run", lambda *a, **k: llamado.append(a))
    vigilante.asegurar_tailscale()
    assert llamado == []


class _R:
    def __init__(self, salida="", codigo=0):
        self.stdout, self.stderr, self.returncode = salida, "", codigo


def _windows(monkeypatch, estado):
    import json
    llamados = []

    def run(args, **k):
        llamados.append(args)
        return _R(json.dumps(estado)) if args[1:3] == ["serve", "status"] else _R()
    monkeypatch.setattr(vigilante.os, "name", "nt")
    monkeypatch.setattr(vigilante, "_ejecutable_tailscale", lambda: "tailscale.exe")
    monkeypatch.setattr(vigilante.subprocess, "run", run)
    return llamados


def test_en_windows_agrega_solo_la_8443(monkeypatch):
    llamados = _windows(monkeypatch, VIGILANCIA_EN_LA_RAIZ)
    vigilante.asegurar_tailscale()
    assert llamados[-1] == ["tailscale.exe", "serve", "--bg", "--https=8443", "http://127.0.0.1:8750"]
    assert len(llamados) == 2


def test_en_windows_si_ya_esta_no_cambia_nada(monkeypatch):
    con = {"Web": {"x.ts.net:8443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:8750"}}}}}
    llamados = _windows(monkeypatch, con)
    vigilante.asegurar_tailscale()
    assert len(llamados) == 1
