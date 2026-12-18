@echo off
REM Arranca el server y lo mantiene actualizado desde GitHub. Lo usa la tarea programada al iniciar sesion.
REM Si el vigilante se cierra (por ejemplo, porque se actualizo a si mismo), vuelve a arrancar a los 5 segundos.
REM No cambiar este archivo seguido: Windows lo lee mientras corre.
cd /d "%~dp0"
:inicio
".venv\Scripts\python.exe" -m servidor.vigilante
ping -n 6 127.0.0.1 >nul
goto inicio
