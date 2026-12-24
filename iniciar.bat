@echo off
cd /d "%~dp0"
if exist .venv\Scripts\python.exe goto abrir
echo Preparando la app por primera vez...
py -3 -m venv .venv
:abrir
.venv\Scripts\python lanzador.py
echo.
echo La app se detuvo. Si hay un error arriba, mandale una captura a Claude.
pause
