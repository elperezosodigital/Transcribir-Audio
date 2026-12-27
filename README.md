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
- Separa quién habla ("Persona 1", "Persona 2"...) y desde la app le ponés nombre a cada voz.
- Hace el resumen con la plantilla que elijas: reunión general, visita a obra, venta o cotización,
  seguimiento de obra, nota de voz, entrevista, charla, o una personalizada escrita por vos.
- Arma un mapa mental de la reunión.
- Le podés hacer preguntas a una grabación ("¿qué medidas dio el cliente?") y responde la IA del server.
- Exporta a PDF, Word, texto, Markdown y subtítulos, o comparte el audio.
- Saca los **puntos clave** de cada grabación: tareas (con quién y para cuándo), decisiones, preguntas
  abiertas, fechas para la agenda, capítulos por tema y datos de la obra. Cada punto lleva al momento
  del audio de donde sale.
- Junta las tareas de todas las reuniones en una sola lista de **pendientes** para ir tildando.
- **Vocabulario propio**: nombres, marcas y materiales que Whisper tiene que escribir bien, y
  correcciones automáticas ("cuando escribas X, poné Y").
- **Clientes**: cada uno junta sus reuniones, lo pendiente y lo acordado, con su idioma y sus palabras.
- **Marcas y notas**: marcás momentos importantes al grabar o al escuchar, y el resumen los prioriza.
- **Busca en todas las grabaciones** y te dice en qué reunión y en qué minuto se dijo.
- Pone título y etiquetas solas a las grabaciones que llegan con la fecha como nombre.
- Arma un borrador de mensaje de seguimiento para el cliente, en inglés o en español.
- **Fotos** de la obra (pizarrón, etiquetas, medidas) guardadas con la reunión y con su minuto.
- Cada tarea, decisión y pregunta muestra la **frase exacta** de donde sale, para verificarla.
- **Recuerda las voces**: le ponés nombre a una voz una vez y en las próximas grabaciones la reconoce sola.
- **Preguntas sobre todas las grabaciones** juntas, con la reunión y el minuto de donde sale cada respuesta.
- Limpia el audio antes de transcribir, puede borrar los audios viejos dejando el texto y **une grabaciones**
  que quedaron partidas.
- En el iPhone: graba con la **pantalla bloqueada**, se abre desde **Siri, Atajos o el botón de acción**
  ("Grabar reunión"), recibe audios de **WhatsApp** con Compartir, guarda lo grabado **sin conexión** y lo
  manda después, salta silencios, muestra el texto **sin muletillas** y tiene **estadísticas** de quién habló cuánto.
- **Precios para confirmar**: en la pestaña Texto, la app resalta cada monto que se dijo y le pone un botón que hace sonar
  solo ese pedacito del audio. "Solo los precios" deja a la vista nada más que esas frases. Si Whisper no escribió un
  número, no lo puede marcar. Pruebas: `pruebas/montos/main.swift`.
- Sirve todo por una API con clave para la app de iPhone, que además puede subir notas de voz.
- Si se apaga a mitad de algo, al volver retoma lo pendiente.

## Instalación en Windows (una sola vez)

En PowerShell:

```powershell
winget install Python.Python.3.12
winget install Microsoft.VCRedist.2015+.x64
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
python -m servidor.usuarios crear hernan
```

El primer usuario que creás queda como administrador. Si ya habías hecho `plaud login`, esa sesión
de Plaud queda conectada a ese usuario.

Probalo a mano con `python -m servidor.app` (la primera vez baja el modelo de Whisper, unos 500 MB).
Cuando veas que anda, dejalo arrancando solo. En PowerShell **como administrador**, dentro de la carpeta:

```powershell
powershell -ExecutionPolicy Bypass -File instalar_tarea.ps1
```

Crea la tarea programada "Transcribir Audio", que arranca el server al prender o reiniciar la PC aunque nadie
inicie sesión en Windows, y lo vuelve a levantar si se cierra. Si Ollama no está andando (normalmente arranca
recién al iniciar sesión), el vigilante lo arranca. No hay ventana: el registro queda en `datos\servidor.log` y
`datos\actualizaciones.log`. Para ver si está andando: `Get-ScheduledTask "Transcribir Audio"` (State: Running).

## Acceso desde el iPhone (Tailscale, gratis)

1. Instalá Tailscale en el server (`winget install Tailscale.Tailscale`) y en el iPhone (App Store),
   y entrá con la misma cuenta en los dos.
2. En el server, en PowerShell:
   ```powershell
   tailscale serve --bg --https=8443 http://127.0.0.1:8750
   ```
   La dirección para la app es `https://nombre-del-server.tu-red.ts.net:8443` (con el `:8443` al final). Va en la
   puerta 8443 porque la raíz de la dirección la puede usar otro programa del server (en SERVER-DEMO, Vigilancia).
   El vigilante deja esta puerta puesta solo si falta (`TAILSCALE_PUERTO=no` en `.env` lo apaga).

Solo los dispositivos de tu red de Tailscale pueden entrar, y además la API pide usuario y contraseña.
Para el equipo: invitá a cada persona a tu red de Tailscale (o compartile solo el server).

## App de iPhone

Está en la carpeta [`ios/`](ios/README.md).

## Usuarios del equipo

Cada persona tiene su usuario y contraseña, ve solo sus reuniones y conecta su propio Plaud.

**Desde la app (lo normal):**

1. El administrador entra a **Cuenta > Usuarios del equipo > +**, pone usuario y nombre, y la app arma una
   contraseña temporal para pasársela a la persona.
2. La persona entra a la app con esa contraseña y la app le pide elegir una propia.
3. En **Cuenta > Mi Plaud** toca **Conectar mi cuenta de Plaud**, entra con su correo y contraseña de Plaud y
   toca Permitir. La cuenta de Plaud queda atada al usuario con el que inició sesión en la app.

Si alguien se olvida la contraseña, el administrador desliza su nombre en **Usuarios del equipo** y le pone una
temporal nueva.

**También desde el server**, en PowerShell dentro de la carpeta del programa (con `.venv` activado):

```powershell
python -m servidor.usuarios crear ana          # pide nombre y contraseña
python -m servidor.usuarios plaud ana          # abre el navegador para conectar el Plaud de Ana
python -m servidor.usuarios lista
python -m servidor.usuarios contrasena ana     # cambia la contraseña y cierra sus sesiones
python -m servidor.usuarios borrar ana
```

Si se conecta Plaud desde el server, la persona tiene que iniciar sesión con su cuenta de Plaud en el
navegador que se abre ahí (si ese navegador tiene abierta otra cuenta de Plaud, cerrala antes).

Los audios que alguien tire en `datos\celular\<usuario>` se cargan a nombre de esa persona.

### Si ya tenías instalada la versión anterior (con CLAVE_API)

1. `git pull` y `pip install -r requirements.txt`.
2. `python -m servidor.usuarios crear hernan`: tus reuniones y tu sesión de Plaud pasan a tu usuario.
3. Reiniciá el server. `CLAVE_API` ya no se usa; podés borrarla del `.env`.
4. Actualizá la app desde TestFlight e iniciá sesión con tu usuario.

## Actualizar el server

Se actualiza solo. `iniciar.bat` arranca el **vigilante** (`python -m servidor.vigilante`), que:

- cada 5 minutos se fija si hay cambios nuevos en GitHub;
- si los hay, espera a que el server no esté transcribiendo, hace `git pull`, instala paquetes nuevos si cambió
  `requirements.txt` y reinicia el server;
- si el server se cae, lo vuelve a levantar.

Desde la app: Cuenta > Server > **Buscar cambios del server ahora** lo hace sin esperar los 5 minutos.
El registro queda en `datos\actualizaciones.log`. Se ajusta en el `.env` con `MINUTOS_ACTUALIZAR` y
`ACTUALIZAR_SOLO=no` para apagarlo.

**Para que funcione**, la carpeta tiene que ser un `git clone` (no un .zip descargado) y no hay que editar a mano
los archivos del programa (lo tuyo va en `.env` y `datos\`, que git no toca).

### Pasar de la versión anterior (una sola vez)

En PowerShell, dentro de la carpeta del programa:

```powershell
git pull
schtasks /End /TN "Transcribir Audio"
taskkill /IM python.exe /F
schtasks /Run /TN "Transcribir Audio"
```

(`taskkill` cierra el server viejo; si tenés otro programa de Python abierto en el server, cerralo a mano en su lugar.)
Desde ahí no hace falta tocar nada más.

## App de iPhone: versión nueva

La app se instala y se actualiza desde TestFlight. En TestFlight, entrá a la app y prendé
**Actualizaciones automáticas**: se instala sola cuando hay versión nueva. En la app, Cuenta > App del iPhone
muestra la versión instalada y un botón que abre TestFlight. El botón de la sección Server actualiza solo el
programa del server, no la app.

## Velocidad esperada (sin tarjeta de video)

- Transcripción con `small`: una reunión de 1 hora tarda unos 5 minutos en un procesador de 4 núcleos.
- Separar quién habla: unos 5 minutos más por hora de audio.
- Resumen y mapa mental con `qwen2.5:7b`: varios minutos más por reunión. Corre en segundo plano.
- Preguntas a una grabación: la primera tarda unos minutos (la IA lee toda la transcripción); las
  siguientes sobre la misma reunión salen más rápido.

## Puntos clave, vocabulario y clientes

- **Puntos clave**: los saca la IA local después del resumen y suman unos minutos por reunión. Puede
  equivocarse, sobre todo con fechas: en la app, tocá un punto para escuchar ese momento. Las reuniones
  que ya tenías no tienen puntos: abrí la pestaña **Puntos** y tocá **Sacar puntos clave**. Para
  apagarlo: `PUNTOS_ACTIVO=no` en el `.env`.
- **Vocabulario**: en la app, **Cuenta > Vocabulario y correcciones**. Las palabras propias se usan
  como pista al transcribir grabaciones nuevas (entran unas 60; primero van las del cliente de esa
  reunión). Las correcciones automáticas se aplican solas después de transcribir.
- **Clientes**: si a un cliente le fijás el idioma, sus grabaciones se transcriben en ese idioma sin
  adivinar. Asigná el cliente antes de tocar **Volver a transcribir** para que tome idioma y palabras.
- **Títulos**: solo se cambian solos los que son una fecha o un nombre genérico ("Recording 12",
  "grabacion-123"). Un título que escribiste vos no se toca.

- **Voces**: la primera vez, abrí una reunión, tocá **Nombres de las personas** y poné tu nombre en tu
  voz. Desde ahí el server te reconoce solo. En **Cuenta > Voces conocidas** ves y borrás las que recuerda.
  Si pone nombres equivocados, subí `UMBRAL_VOZ` (por ejemplo a 0.7). Las reuniones transcritas antes de
  esta versión no tienen huella de voz: tocá **Volver a transcribir** en alguna para empezar.
- **Audios viejos**: con `DIAS_GUARDAR_AUDIO=90` en el `.env`, el server borra una vez por día el audio
  de las reuniones de más de 90 días y deja el texto, el resumen y los puntos. Solo borra lo que está en
  `datos\audios` (lo que tiraste en tu carpeta del celular no se toca).
- **Botón de acción**: en el iPhone, Ajustes > Botón de acción > Atajo > Transcribir > Grabar reunión.

Pruebas del server (no necesitan Ollama ni Whisper): `pip install pytest` y `python -m pytest pruebas`.

- `pruebas/test_romper.py`: 31 maneras de romper el server (subidas raras, números imposibles, pedidos a la vez,
  contraseñas a lo loco, otro usuario metiéndose). Cada una dice qué tiene que pasar.
- `python pruebas/rendimiento.py`: arma una base de mentira con 300 reuniones largas y mide cuánto tarda cada
  pedido de la app, uno por uno y con 16 teléfonos a la vez. No toca la base real.

## Quién habla

La separación de voces es automática (sherpa-onnx, corre en el procesador, sin cuentas ni pagos). La
primera vez baja unos 75 MB de modelos de GitHub a `datos\modelos`. Si en una reunión juntó dos voces
o separó de más, en la app andá a **Nombres de las personas** y elegí **Volver a separar las voces**
indicando cuántas personas hablan. Para apagarla: `HABLANTES_ACTIVO=no` en el `.env`.

Las reuniones que ya estaban transcritas no tienen hablantes: tocá **Volver a transcribir** en las
que te interesen.

## API (la usa la app de iPhone)

Primero `POST /api/login` con `{"usuario": "...", "contrasena": "..."}` devuelve un `token`.
Todas las demás rutas piden el encabezado `Authorization: Bearer <token>` y solo muestran las
reuniones de ese usuario.

| Método | Ruta | Para qué |
|---|---|---|
| GET | `/api/reuniones?buscar=texto` | Lista de reuniones (busca en título, transcripción y resumen) |
| GET | `/api/reuniones/{id}` | Detalle: segmentos con tiempos, resumen, estado |
| GET | `/api/reuniones/{id}/texto` | Resumen + transcripción en texto, para compartir o pasar a Claude |
| GET | `/api/reuniones/{id}/srt` | Subtítulos |
| GET | `/api/reuniones/{id}/audio` | El audio original |
| POST | `/api/reuniones` | Subir un audio (multipart: `archivo`, `titulo` opcional) |
| PATCH | `/api/reuniones/{id}` | Cambiar el título (`{"titulo": "..."}`) |
| POST | `/api/reuniones/{id}/reprocesar` | Volver a transcribir (opcional `{"personas": 3}` si sabés cuántos hablan) |
| PATCH | `/api/reuniones/{id}` | También nombres de las voces: `{"hablantes": {"0": "Kamal"}}` |
| GET | `/api/plantillas` | Plantillas de resumen disponibles |
| POST | `/api/reuniones/{id}/resumen` | Rehacer resumen y mapa mental con otra plantilla (`{"plantilla": "visita_obra"}`) |
| GET | `/api/reuniones/{id}/preguntas` | Preguntas hechas a la grabación y sus respuestas |
| POST | `/api/reuniones/{id}/preguntas` | Preguntarle algo (`{"pregunta": "..."}`); la respuesta llega sola en un rato |
| DELETE | `/api/reuniones/{id}/preguntas` | Borrar la charla |
| GET | `/api/reuniones/{id}/exportar?formato=pdf&incluir=resumen,mapa,transcripcion` | Archivo PDF, docx, md o txt |
| POST | `/api/reuniones/{id}/puntos` | (Volver a) sacar los puntos clave; lo tildado y lo escrito a mano se conserva |
| POST | `/api/reuniones/{id}/puntos/nuevo` | Agregar una tarea a mano (`{"texto": "...", "fecha": "2026-12-20"}`) |
| PATCH / DELETE | `/api/puntos/{id}` | Tildar (`{"hecho": true}`), editar o borrar un punto |
| GET | `/api/pendientes?todas=false` | Tareas de todas las reuniones juntas |
| POST | `/api/reuniones/{id}/seguimiento?idioma=en` | Borrador de mensaje para el cliente (llega como una respuesta en preguntas) |
| POST | `/api/reuniones/{id}/corregir` | Buscar y reemplazar en toda la reunión (`{"buscar", "por", "recordar"}`) |
| GET / PUT | `/api/vocabulario` | Palabras propias y correcciones automáticas |
| GET | `/api/buscar?q=texto` | En qué reuniones y en qué minuto se dijo algo |
| GET / POST | `/api/clientes` | Lista de clientes / crear uno |
| GET / PATCH / DELETE | `/api/clientes/{id}` | Ficha del cliente (reuniones, pendientes, acuerdos) / editar / borrar |
| PATCH | `/api/reuniones/{id}` | También `marcas`, `notas`, `cliente_id` (0 = sin cliente) y `etiquetas` |
| POST | `/api/reuniones/{id}/fotos` | Subir una foto (multipart: `archivo`, `seg` y `nota` opcionales) |
| GET / DELETE | `/api/fotos/{id}` | Ver / borrar una foto |
| GET / DELETE | `/api/voces`, `/api/voces/{nombre}` | Voces que reconoce solo / olvidar una |
| GET / POST / DELETE | `/api/preguntas` | Preguntas sobre todas las grabaciones (`{"pregunta": "..."}`) |
| DELETE | `/api/reuniones/{id}/audio` | Borrar solo el audio (queda el texto) |
| POST | `/api/reuniones/unir` | Unir grabaciones en una nueva (`{"ids": [3, 4], "titulo": "..."}`) |
| DELETE | `/api/reuniones/{id}` | Borrar |
| POST | `/api/revisar` | Buscar grabaciones nuevas ya |
| GET | `/api/estado` | Qué está haciendo el server |
| GET | `/api/version` | Versión del server, última revisión de GitHub y última versión de la app |
| POST | `/api/actualizar` | Buscar cambios en GitHub ya (sin esperar los 5 minutos) |
| GET | `/api/ocupado` | Sin sesión: si está transcribiendo (lo usa el vigilante) |
| GET | `/api/yo` | Datos del usuario y si tiene Plaud conectado |
| POST | `/api/contrasena` | Cambiar la contraseña (`{"actual": "...", "nueva": "..."}`) |
| POST | `/api/plaud/conectar` | Empieza a conectar el Plaud del usuario de la sesión; devuelve la página de Plaud |
| POST | `/api/plaud/terminar` | Termina la conexión con la dirección a la que mandó Plaud (`{"url": "http://localhost:8199/auth/callback?..."}`) |
| DELETE | `/api/plaud` | Desconecta su Plaud |
| GET | `/api/usuarios` | Solo admin: el equipo |
| POST | `/api/usuarios` | Solo admin: crea un usuario con contraseña temporal |
| POST | `/api/usuarios/{id}/contrasena` | Solo admin: contraseña temporal para quien se la olvidó |
| POST | `/api/logout` | Cerrar la sesión |

## Transcribir un archivo suelto

```powershell
python -m servidor.transcribir "C:\Grabaciones\reunion.m4a"
```
