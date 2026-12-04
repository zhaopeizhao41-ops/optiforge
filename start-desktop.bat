@echo off
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-desktop.ps1" -SkipBuild %*
if errorlevel 1 (
  echo.
  echo [OptiForge] Launch failed with code %errorlevel%.
  pause
)
