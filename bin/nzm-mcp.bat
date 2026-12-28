@echo off
chcp 65001 >nul
setlocal
for %%I in ("%~dp0..") do set "NZM_ROOT=%%~fI"
set "PYTHONPATH=%NZM_ROOT%\manager;%NZM_ROOT%\shared_code"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
if not defined NZ_MEDIA_ROOT set "NZ_MEDIA_ROOT=%NZM_ROOT%"
set "NZM_PY=python"
if exist "%NZM_ROOT%\.venv\Scripts\python.exe" set "NZM_PY=%NZM_ROOT%\.venv\Scripts\python.exe"
if not exist "%NZM_ROOT%\.venv\Scripts\python.exe" if exist "%NZM_ROOT%\shared\py312\Scripts\python.exe" set "NZM_PY=%NZM_ROOT%\shared\py312\Scripts\python.exe"
"%NZM_PY%" -m media_manager.mcp_server %*
