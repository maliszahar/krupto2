@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0\.."
echo ========================================================
echo   Crypto AI Scalper Pro  2 Z - підготовка програми
echo ========================================================
where node >nul 2>nul || (echo ПОМИЛКА: спершу встановіть Node.js 22 LTS з nodejs.org & pause & exit /b 1)
where npm >nul 2>nul || (echo ПОМИЛКА: npm не знайдено. Перевстановіть Node.js. & pause & exit /b 1)
where python >nul 2>nul || (echo ПОМИЛКА: спершу встановіть Python 3.11 з python.org та позначте Add Python to PATH. & pause & exit /b 1)
if not exist .venv\Scripts\python.exe (
  echo Створюємо окреме середовище Python...
  python -m venv .venv || (echo Не вдалося створити Python-середовище. & pause & exit /b 1)
)
echo Встановлюємо потрібні пакети Python...
.venv\Scripts\python.exe -m pip install --upgrade pip
if errorlevel 1 (echo Не вдалося оновити pip. Перевірте інтернет. & pause & exit /b 1)
.venv\Scripts\python.exe -m pip install --require-hashes -r backend\requirements-lock.txt
if errorlevel 1 (echo Не вдалося встановити пакети Python. & pause & exit /b 1)
echo Встановлюємо компоненти програми...
call npm install
if errorlevel 1 (echo Не вдалося встановити компоненти Node.js. & pause & exit /b 1)
echo.
echo Готово! Для запуску двічі натисніть START.bat.
if not "%KRP_NO_PAUSE%"=="1" pause
