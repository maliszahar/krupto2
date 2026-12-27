@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0\.."
if not exist node_modules (echo Спершу запустіть SETUP.bat. & pause & exit /b 1)
echo Створюємо frontend build для розробки. Це ще не Windows installer.
npm run build
if errorlevel 1 (echo Build не пройшов. Перевірте помилку вище. & pause & exit /b 1)
echo Готово. Файли зібрані в каталозі dist.
pause
