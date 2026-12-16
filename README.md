# Transcribir Audio

Programa que transcribe grabaciones (Plaud, celular, WhatsApp, etc.) con **Whisper** y, si querés,
saca un **resumen y notas de reunión** (decisiones, tareas pendientes, dudas) con Claude.

Todo el reconocimiento de voz corre en tu máquina: los audios no salen de tu PC.
Solo el texto se manda a Claude cuando pedís resumen.

## Qué deja por cada audio

En `salida/<nombre del audio>/`:

| Archivo | Qué es |
|---|---|
| `transcripcion.txt` | Texto completo con la hora de cada frase, `[mm:ss]` |
| `subtitulos.srt` | Subtítulos para video |
| `notas.md` / `notas.docx` | Resumen, temas, acuerdos, tareas y dudas (solo con clave de Claude) |
| `info.json` | Idioma detectado, duración y cuánto tardó |

## Instalación (Windows)

1. Instalá **Python 3.11 o más nuevo** desde python.org (marcá "Add Python to PATH").
2. Instalá **ffmpeg**: en PowerShell, `winget install Gyan.FFmpeg`.
3. En la carpeta del programa:
   ```powershell
   python -m venv .venv
   .venv\Scripts\activate
   pip install -r requirements.txt
   ```
4. (Opcional, para resúmenes) Guardá tu clave de la API de Claude:
   ```powershell
   setx ANTHROPIC_API_KEY "tu-clave"
   ```
   y abrí una ventana nueva de PowerShell.

Si la PC tiene tarjeta NVIDIA, el programa la usa sola y va varias veces más rápido
(hace falta tener los drivers de NVIDIA al día).

## Uso

Audios puntuales:
```powershell
python transcriptor.py "C:\Grabaciones\reunion cliente.m4a"
```

Modo automático: vigila una carpeta y procesa cada audio nuevo que caiga ahí
(por ejemplo la carpeta donde exportás de Plaud, o una carpeta de Google Drive
sincronizada con el celular):
```powershell
python transcriptor.py --vigilar "C:\Grabaciones" --salida "C:\Transcripciones"
```

Opciones:

- `--modelo small|medium|large-v3|turbo`: más grande = más preciso pero más lento.
  `small` anda bien en cualquier PC; con tarjeta NVIDIA conviene `turbo` o `large-v3`.
- `--idioma es` o `--idioma en`: fuerza el idioma (si no, lo detecta solo).
- `--sin-resumen`: solo transcribe.

## Referencia de velocidad

Con el modelo `small` en un procesador de 4 núcleos sin tarjeta de video, una reunión de
65 minutos tardó unos 5 minutos.
