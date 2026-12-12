@echo off
setlocal
cd /d "%~dp0.."
if not exist "runtime\python\python.exe" (
  echo This updater requires a manifest-enabled portable package.
  pause
  exit /b 1
)
if /i "%~1"=="apply" goto apply
if /i "%~1"=="rollback" goto rollback
if /i "%~1"=="cancel" goto cancel
if /i "%~1"=="status" goto status
if not "%~1"=="" exit /b 1
choice /C ARCSQ /M "A=Apply R=Rollback C=Cancel S=Status Q=Quit"
if errorlevel 5 exit /b 0
if errorlevel 4 goto status
if errorlevel 3 goto cancel
if errorlevel 2 goto rollback
if errorlevel 1 goto apply
exit /b 1
:apply
"runtime\python\python.exe" -B scripts\portable_update.py apply
goto finish
:rollback
"runtime\python\python.exe" -B scripts\portable_update.py rollback
goto finish
:cancel
"runtime\python\python.exe" -B scripts\portable_update.py cancel
goto finish
:status
"runtime\python\python.exe" -B scripts\portable_update.py status
:finish
set "rc=%ERRORLEVEL%"
pause
exit /b %rc%
