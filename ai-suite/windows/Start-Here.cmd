@echo off
rem AtlasOS with local AI: sets up the AI, asks which features to keep, then opens Atlas Manager.
rem Run it as the user who will use this PC (not "Run as administrator").
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0aisuite\windows\start.ps1" -Dist "%~dp0." %*
echo.
pause
