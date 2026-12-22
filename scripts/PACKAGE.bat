@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0\.."
where python >nul 2>nul || (echo ПОМИЛКА: Python не знайдено. & pause & exit /b 1)
echo Створюємо ZIP-вихідний пакет Crypto AI Scalper Pro  2 Z з версією з package.json.
if exist .venv\Scripts\python.exe (
  .venv\Scripts\python.exe scripts\package_zip.py
) else (
  python scripts\package_zip.py
)
if errorlevel 1 (echo Не вдалося створити ZIP. & pause & exit /b 1)
echo ZIP збережено в каталозі release. Розпакуйте його та запустіть SETUP.bat.
pause
