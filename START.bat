@echo off
setlocal
cd /d "%~dp0"
if not exist "scripts\portable_update.py" (
  echo Installation check failed: missing scripts/portable_update.py
  goto failed
)
if exist "release.json" goto portable
if exist "runtime\" goto portable
where py >nul 2>&1
if errorlevel 1 (
  echo Python 3.14 x64 is required when running from source.
  echo Download it from https://www.python.org/downloads/
  goto failed
)
if not exist ".venv\Scripts\python.exe" (
  py -3.14 -I -B scripts\portable_update.py check-files
  if errorlevel 1 goto failed
  call "%~dp0scripts\setup_windows.bat"
  if errorlevel 1 goto failed
)
".venv\Scripts\python.exe" -I -B scripts\portable_update.py run-source
if errorlevel 1 goto failed
exit /b 0
:portable
if not exist "runtime\python\python.exe" (
  echo Installation check failed: missing runtime/python/python.exe
  goto failed
)
if not exist "runtime\python\pythonw.exe" (
  echo Installation check failed: missing runtime/python/pythonw.exe
  goto failed
)
"runtime\python\python.exe" -B scripts\portable_update.py run
if errorlevel 1 goto failed
exit /b 0
:failed
echo Restore the complete matching distribution or reinstall the required dependencies.
pause
exit /b 1
