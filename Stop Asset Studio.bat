@echo off
title Asset Studio Light - Stop
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0stop-studio.ps1"
echo.
pause
