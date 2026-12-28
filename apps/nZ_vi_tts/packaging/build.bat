@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0.."
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" packaging\build.py %*
  goto done
)
if exist "..\..\shared\py312\Scripts\python.exe" (
  "..\..\shared\py312\Scripts\python.exe" packaging\build.py %*
  goto done
)
py packaging\build.py %*
:done
set "RC=%errorlevel%"
if not "%RC%"=="0" pause
exit /b %RC%
