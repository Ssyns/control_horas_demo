@echo off
chcp 65001 >nul
title Desinstalar Control de Horas (demo)
echo ============================================
echo  Desinstalar la DEMO de Control de Horas
echo ============================================
echo.
echo Esto cierra la demo si esta abierta y borra esta
echo carpeta completa (incluidos los datos de ejemplo).
echo ATENCION: si tienes abierta la version REAL de la
echo app, tambien se cerrara (no pierde datos).
echo.
choice /C SN /M "Continuar? [S]i / [N]o"
if errorlevel 2 goto cancel
taskkill /IM ControlDeHoras.exe /F >nul 2>&1
start "" /b powershell -NoProfile -WindowStyle Hidden -Command "Start-Sleep -Seconds 2; Remove-Item -LiteralPath '%~dp0' -Recurse -Force"
echo.
echo La carpeta de la demo se eliminara en 2 segundos.
timeout /t 4 >nul
exit /b 0
:cancel
echo.
echo Cancelado. No se borro nada.
pause
exit /b 1
