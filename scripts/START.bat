@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0\.."
if not exist node_modules (echo Спершу запустіть SETUP.bat. & pause & exit /b 1)
if not exist .venv\Scripts\python.exe (echo Спершу запустіть SETUP.bat. & pause & exit /b 1)
echo Запускаємо Crypto AI Scalper Pro. Не закривайте це вікно, поки працює програма.
npm run dev
if errorlevel 1 (echo Програма завершилась із помилкою. Запустіть DIAGNOSTICS.bat для перевірки. & pause)
