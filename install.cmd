@echo off
rem Double-click, or run from a terminal, to install AoA.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\install.ps1" %*
if errorlevel 1 pause
