@echo off
REM Arranca el servidor de transcripción. Lo usa la tarea programada al iniciar sesión.
cd /d "%~dp0"
call .venv\Scripts\activate.bat
python -m servidor.app
