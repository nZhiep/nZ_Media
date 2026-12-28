@echo off
chcp 65001 >nul
setlocal
for %%I in ("%~dp0..") do set "NZM_ROOT=%%~fI"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "NZM_PY=python"
if exist "%NZM_ROOT%\.venv\Scripts\python.exe" set "NZM_PY=%NZM_ROOT%\.venv\Scripts\python.exe"
if not exist "%NZM_ROOT%\.venv\Scripts\python.exe" if exist "%NZM_ROOT%\shared\py312\Scripts\python.exe" set "NZM_PY=%NZM_ROOT%\shared\py312\Scripts\python.exe"
if not defined NZ_MEDIA_ROOT set "NZ_MEDIA_ROOT=%NZM_ROOT%"
if not defined NZM_EXE if exist "%NZM_ROOT%\dist\nzm.exe" set "NZM_EXE=%NZM_ROOT%\dist\nzm.exe"
if not defined NZM_MODELS_DIR set "NZM_MODELS_DIR=%NZM_ROOT%\models"
if not defined NZM_AI_DIR set "NZM_AI_DIR=%NZM_ROOT%\NZM-AI"
if not defined NZM_ORT_DML_DIR set "NZM_ORT_DML_DIR=%NZM_ROOT%\shared\ort_dml"
if not defined NZM_TTS_DEPS_DIR set "NZM_TTS_DEPS_DIR=%NZM_ROOT%\shared\tts_deps"
if not defined NZM_PYTHON set "NZM_PYTHON=%NZM_PY%"
if not defined NZM_SEPARATE_PYTHON set "NZM_SEPARATE_PYTHON=%NZM_PY%"
if not defined NZM_CLASSIFY_PYTHON set "NZM_CLASSIFY_PYTHON=%NZM_PY%"
if not defined NZM_TTS_PYTHON set "NZM_TTS_PYTHON=%NZM_PY%"
set "NZCOMIC_IN_NZSYSTEM=1"
"%NZM_PY%" "%NZM_ROOT%\apps\nZ_ComicVideoEditor\cli.py" %*
