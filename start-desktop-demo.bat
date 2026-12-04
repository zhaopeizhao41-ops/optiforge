@echo off
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-desktop.ps1" -Demo -SkipBuild %*
if errorlevel 1 (
  echo.
  echo [OptiForge] Demo launch failed with code %errorlevel%.
  pause
)
