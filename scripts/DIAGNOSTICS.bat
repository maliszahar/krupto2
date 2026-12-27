@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0\.."
echo ДІАГНОСТИКА CRYPTO AI SCALPER PRO
echo -------------------------------
where node && node --version || echo Node.js не знайдений.
where npm && npm --version || echo npm не знайдений.
where python && python --version || echo Python не знайдений.
if exist .venv\Scripts\python.exe .venv\Scripts\python.exe -c "import fastapi,httpx; print('Python-пакети: OK')" || echo Python-пакети не готові.
if exist node_modules (echo Node.js-пакети: встановлені) else echo Node.js-пакети: не встановлені.
if exist .venv\Scripts\python.exe (.venv\Scripts\python.exe -m backend.app.diagnostics) else echo Python environment: не створено. Запустіть SETUP.bat.
pause
