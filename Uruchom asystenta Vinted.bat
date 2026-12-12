@echo off
chcp 65001 >nul
title Vinted Listing Assistant
cd /d "%~dp0"
rem Po kilku sekundach otworz kolejke w przegladarce
start "" /b cmd /c "timeout /t 5 /nobreak >nul & start http://127.0.0.1:8765/queue"
".venv\Scripts\python.exe" app.py
echo.
echo Aplikacja zostala zatrzymana. Nacisnij dowolny klawisz, aby zamknac okno.
pause >nul
