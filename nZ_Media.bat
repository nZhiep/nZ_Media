@echo off
chcp 65001 >nul
setlocal
set "NZM_ROOT=%~dp0"
set "PYTHONPATH=%NZM_ROOT%manager"
set "PYTHONUTF8=1"

if exist "%NZM_ROOT%.venv\Scripts\python.exe" (
  "%NZM_ROOT%.venv\Scripts\python.exe" -m media_manager gui %*
  goto check_rc
)
if exist "%NZM_ROOT%shared\py312\Scripts\python.exe" (
  "%NZM_ROOT%shared\py312\Scripts\python.exe" -m media_manager gui %*
  goto check_rc
)
where py >nul 2>nul
if not errorlevel 1 (
  py -m media_manager gui %*
  goto check_rc
)
python -m media_manager gui %*

:check_rc
set "RC=%errorlevel%"
if "%RC%"=="0" exit /b 0
echo.
echo [nZ Media] Khoi chay that bai (ma loi %RC%).
pause
exit /b %RC%
