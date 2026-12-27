@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
echo ========================================================
echo   Windows acceptance check - Crypto AI Scalper Pro 2 Z
echo ========================================================
echo Checking source version...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$p = Get-Content -Raw -LiteralPath '%~dp0package.json' | ConvertFrom-Json; if ($p.version -ne '0.1.14') { Write-Error ('Expected 0.1.14; found ' + $p.version); exit 1 }"
if errorlevel 1 (
  echo Wrong source folder. Extract the 0.1.14 ZIP to a new directory and run this file there.
  pause
  exit /b 1
)
echo This test will deliberately crash and verify recovery of only its own backend child.
echo Close any normally running app window before continuing; do not terminate unknown processes.
echo Preparing dependencies if needed...
set "KRP_NO_PAUSE=1"
call "%~dp0SETUP.bat"
set "SETUP_RESULT=%ERRORLEVEL%"
set "KRP_NO_PAUSE="
if not "%SETUP_RESULT%"=="0" (
  echo Setup failed with exit code %SETUP_RESULT%.
  pause
  exit /b %SETUP_RESULT%
)
echo.
echo Running Windows acceptance checks...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\WINDOWS_ACCEPTANCE.ps1" -AppRoot "%~dp0."
set "TEST_RESULT=%ERRORLEVEL%"
echo.
echo Acceptance script exit code: %TEST_RESULT%
pause
exit /b %TEST_RESULT%
