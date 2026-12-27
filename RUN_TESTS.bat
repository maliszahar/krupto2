@echo off
chcp 65001 >nul
call "%~dp0scripts\RUN_TESTS.bat" %*
