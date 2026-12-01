@echo off
REM Starts the assistant backend + dashboard on http://localhost:8000 (make sure the Ollama app is running).
cd /d "%~dp0backend"
".venv\Scripts\python.exe" -m app.main
pause
