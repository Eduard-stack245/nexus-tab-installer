@echo off
setlocal
for %%I in ("%~dp0..") do set "NXI_ROOT=%%~fI"
cd /d "%TEMP%"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0UNINSTALL.ps1" -Root "%NXI_ROOT%"
exit /b %errorlevel%
