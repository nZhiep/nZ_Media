@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "UV_SYSTEM_CERTS=true"
set "UV_LINK_MODE=copy"
echo [1/2] Khoi tao moi truong Python 3.12 cuc bo (.venv) va cai thu vien TTS local...
where uv >nul 2>nul
if %errorlevel%==0 (
  if not exist ".venv\Scripts\python.exe" uv venv --python 3.12 .venv
  uv pip install --python .venv\Scripts\python.exe -r requirements.txt
  if errorlevel 1 goto fail
  set "PY=.venv\Scripts\python.exe"
) else (
  set "PY="
  if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
  if not defined PY where py >nul 2>nul && set "PY=py"
  if not defined PY where python >nul 2>nul && set "PY=python"
  if not defined PY goto nopy
  %PY% deps.py mcp
  if errorlevel 1 goto fail
)
echo.
echo [2/2] Cai skill va dang ky MCP server cho Claude...
%PY% setup_claude.py
echo.
echo Xong (100%% Local - Giong mien Bac). Mo ung dung bang start.bat.
pause
goto :eof
:nopy
echo Chua co Python / uv. Cai Python 3.12 hoac uv roi chay lai install.bat.
pause
goto :eof
:fail
echo Cai thu vien that bai. Kiem tra ket noi internet lan dau roi chay lai.
pause
