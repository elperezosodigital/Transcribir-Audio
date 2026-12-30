# App de iPhone

SwiftUI, iOS 17 o más nuevo. Muestra las reuniones que transcribe el server, con resumen,
transcripción con tiempos y quién habla (tocás una frase y el audio salta ahí), búsqueda, grabación
desde el iPhone, subida de audios y un botón para pasarle la reunión a Claude por la hoja de compartir.

Cada reunión tiene cuatro pestañas: **Resumen** (con botón para cambiar la plantilla), **Texto**
(la transcripción), **Mapa** (mapa mental, se acerca pellizcando) y **Preguntar** (le hacés preguntas
a la grabación y responde la IA del server). En el menú `…` están **Exportar** (PDF, Word, texto,
Markdown, subtítulos o audio) y **Nombres de las personas**.

## Armar el proyecto en la Mac

Opción A, con XcodeGen (recomendada):

```bash
brew install xcodegen
cd ios
xcodegen
open TranscribirAudio.xcodeproj
```

Opción B, a mano: en Xcode, File > New > Project > iOS App (SwiftUI, nombre TranscribirAudio),
borrá los archivos `ContentView.swift` y `TranscribirAudioApp.swift` que crea Xcode, y arrastrá
todos los `.swift` de la carpeta `TranscribirAudio/`. En la pestaña Info del target agregá
`Privacy - Microphone Usage Description`.

Compilar desde la terminal, sin abrir Xcode (si `xcode-select` apunta a las Command Line Tools,
el `DEVELOPER_DIR` evita tener que cambiarlo con sudo):

```bash
cd ios
xcodegen
DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer xcodebuild -project TranscribirAudio.xcodeproj \
  -scheme TranscribirAudio -destination 'generic/platform=iOS Simulator' -derivedDataPath build \
  CODE_SIGNING_ALLOWED=NO build
```

Después, en Signing & Capabilities elegí tu equipo de Apple Developer y corré en tu iPhone.

## Conectarla al server

Cada persona del equipo entra con su usuario y contraseña (los crea el administrador en el server,
ver el README principal). En la app, tocá el ícono de la persona y poné:

- **Usuario** y **contraseña**.

La dirección del server ya viene en la app (`TRANSCRIBIR_SERVER_HOST` en `Base.xcconfig`; vacía, la app la pide).
Está detrás de Cloudflare Access: antes de compilar, copiá `Claves.ejemplo.xcconfig` como `Claves.xcconfig` y pegá
la clave de servicio. Git ignora ese archivo: no lo subás. Sin él la app compila, pero avisa que falta la clave.
La clave queda dentro de la app compilada: es una traba más, y lo que protege los datos es el usuario y la contraseña.

Cada uno ve solo sus reuniones. Desde la misma pantalla se cambia la contraseña o se cierra sesión.
