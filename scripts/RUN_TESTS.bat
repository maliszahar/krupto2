@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0\.."
.venv\Scripts\python.exe -m pytest backend\tests -q
if errorlevel 1 (echo Python-тести не пройшли. & pause & exit /b 1)
npm run typecheck
if errorlevel 1 (echo Перевірка TypeScript не пройшла. & pause & exit /b 1)
npm test
if errorlevel 1 (echo Frontend-тести не пройшли. & pause & exit /b 1)
echo Усі налаштовані перевірки пройшли.
pause
