"""Servidor de transcripción: baja grabaciones de Plaud, las transcribe con Whisper y las sirve a la app de iPhone."""
import os
import sys

if sys.platform == "win32":
    # Whisper (ctranslate2) y sherpa-onnx necesitan las DLL de Visual C++ (msvcp140.dll...). Si el server no tiene
    # instalado el "Visual C++ Redistributable", las trae el paquete msvc-runtime dentro del .venv: acá le decimos a
    # Windows que las busque ahí. Si no están, no pasa nada.
    for _carpeta in {sys.prefix, os.path.join(sys.prefix, "Scripts"), os.path.dirname(sys.executable)}:
        if os.path.isfile(os.path.join(_carpeta, "msvcp140.dll")):
            try:
                os.add_dll_directory(_carpeta)
            except OSError:
                pass
