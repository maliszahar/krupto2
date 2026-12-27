@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0\.."
if not exist node_modules (echo Спершу запустіть SETUP.bat. & pause & exit /b 1)
if not exist .venv\Scripts\python.exe (echo Спершу запустіть SETUP.bat. & pause & exit /b 1)
echo Запускаємо Crypto AI Scalper Pro  2 Z. Не закривайте це вікно, поки працює програма.
call npm run dev
set "APP_EXIT_CODE=%ERRORLEVEL%"
if not "%APP_EXIT_CODE%"=="0" goto :start_failed
rem Normal exit (window closed): the console closes with the app, no key press.
echo Програма завершила роботу.
exit /b 0
:start_failed
echo Програма завершилась із кодом %APP_EXIT_CODE%. Не закривайте це вікно, сфотографуйте повідомлення вище та запустіть DIAGNOSTICS.bat.
echo.
echo Натисніть будь-яку клавішу, щоб закрити це вікно.
pause >nul
exit /b %APP_EXIT_CODE%
