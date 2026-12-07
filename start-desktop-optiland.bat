@echo off
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-desktop.ps1" -Engine optiland -SkipBuild %*
if errorlevel 1 (
  echo.
  echo [OptiForge] Optiland desktop launch failed with code %errorlevel%.
  pause
)
