@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0\.."
.venv\Scripts\python.exe -c "import pytest" >nul 2>nul
if errorlevel 1 (
  echo Встановлюємо test-only Python залежності...
  .venv\Scripts\python.exe -m pip install --require-hashes -r backend\requirements-dev-lock.txt
  if errorlevel 1 (echo Не вдалося встановити Python test-залежності. & pause & exit /b 1)
)
.venv\Scripts\python.exe -m pytest backend\tests -q
if errorlevel 1 (echo Python-тести не пройшли. & pause & exit /b 1)
npm run typecheck
if errorlevel 1 (echo Перевірка TypeScript не пройшла. & pause & exit /b 1)
npm test
if errorlevel 1 (echo Frontend-тести не пройшли. & pause & exit /b 1)
echo Усі налаштовані перевірки пройшли.
pause
