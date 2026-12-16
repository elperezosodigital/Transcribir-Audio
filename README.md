# Transcribir Audio

Grabás con **Plaud** (o con el celular), tu **server Windows** baja el audio, lo transcribe con
**Whisper** y arma un **resumen con notas de la reunión** usando un modelo de IA local (Ollama).
Después lo ves todo en la **app de iPhone**.

Todo corre en tu server: sin suscripciones y sin gastar los minutos de transcripción de Plaud
(solo se baja el audio original).

```
Plaud ──► nube de Plaud ──► server Windows (Whisper + Ollama) ──► API ──► app de iPhone
                              ▲
celular (subida desde la app o carpeta sincronizada)
```

## Qué hace el servidor

- Cada 10 minutos (configurable) revisa si hay grabaciones nuevas en Plaud y baja el audio.
- También vigila una carpeta (`datos\celular`) por si tirás audios ahí.
- Transcribe con Whisper, con la hora de cada frase.
- Hace el resumen: resumen, temas, decisiones, tareas pendientes y dudas.
- Sirve todo por una API con clave para la app de iPhone, que además puede subir notas de voz.
- Si se apaga a mitad de algo, al volver retoma lo pendiente.

## Instalación en Windows (una sola vez)

En PowerShell:

```powershell
winget install Python.Python.3.12
winget install Gyan.FFmpeg
winget install OpenJS.NodeJS.LTS
winget install Ollama.Ollama
```

Cerrá y abrí PowerShell de nuevo, y después:

```powershell
# 1. Herramienta oficial de Plaud e inicio de sesión (abre el navegador)
npm install -g @plaud-ai/cli
plaud login

# 2. Modelo local para los resúmenes (unos 5 GB; pedí qwen2.5:3b si el server tiene menos de 16 GB de RAM)
ollama pull qwen2.5:7b

# 3. El programa
git clone https://github.com/elperezosodigital/transcribir-audio
cd transcribir-audio
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.ejemplo .env
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Abrí `.env` con el Bloc de notas y pegá la clave que te imprimió el último comando en `CLAVE_API=`.

Probalo a mano con `python -m servidor.app` (la primera vez baja el modelo de Whisper, unos 500 MB).
Cuando veas que anda, dejalo arrancando solo:

```powershell
powershell -ExecutionPolicy Bypass -File instalar_tarea.ps1
```

El registro queda en `datos\servidor.log`.

## Acceso desde el iPhone (Tailscale, gratis)

1. Instalá Tailscale en el server (`winget install Tailscale.Tailscale`) y en el iPhone (App Store),
   y entrá con la misma cuenta en los dos.
2. En el server, en PowerShell:
   ```powershell
   tailscale serve --bg 8750
   ```
   Te muestra una dirección del tipo `https://nombre-del-server.tu-red.ts.net`. Esa es la que va en la app.

Solo tus dispositivos conectados a Tailscale pueden entrar, y además la API pide la clave.

## App de iPhone

Está en la carpeta [`ios/`](ios/README.md).

## Velocidad esperada (sin tarjeta de video)

- Transcripción con `small`: una reunión de 1 hora tarda unos 5 minutos en un procesador de 4 núcleos.
- Resumen con `qwen2.5:7b`: varios minutos más por reunión. Corre en segundo plano.

## API (la usa la app de iPhone)

Todas las rutas piden el encabezado `Authorization: Bearer <CLAVE_API>`.

| Método | Ruta | Para qué |
|---|---|---|
| GET | `/api/reuniones?buscar=texto` | Lista de reuniones (busca en título, transcripción y resumen) |
| GET | `/api/reuniones/{id}` | Detalle: segmentos con tiempos, resumen, estado |
| GET | `/api/reuniones/{id}/texto` | Resumen + transcripción en texto, para compartir o pasar a Claude |
| GET | `/api/reuniones/{id}/srt` | Subtítulos |
| GET | `/api/reuniones/{id}/audio` | El audio original |
| POST | `/api/reuniones` | Subir un audio (multipart: `archivo`, `titulo` opcional) |
| PATCH | `/api/reuniones/{id}` | Cambiar el título (`{"titulo": "..."}`) |
| POST | `/api/reuniones/{id}/reprocesar` | Volver a transcribir |
| DELETE | `/api/reuniones/{id}` | Borrar |
| POST | `/api/revisar` | Buscar grabaciones nuevas ya |
| GET | `/api/estado` | Qué está haciendo el server |

## Transcribir un archivo suelto

```powershell
python -m servidor.transcribir "C:\Grabaciones\reunion.m4a"
```
