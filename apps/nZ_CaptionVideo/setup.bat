@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo === nZ_CaptionVideo - cai dat ===
if not exist .venv (
  py -3 -m venv .venv 2>nul || python -m venv .venv
)
.venv\Scripts\python.exe -m pip install --upgrade pip
where nvidia-smi >nul 2>nul
if %errorlevel%==0 (
  echo Phat hien card NVIDIA - cai torch CUDA 12.8 va thu vien GPU...
  .venv\Scripts\python.exe -m pip install torch --index-url https://download.pytorch.org/whl/cu128
  .venv\Scripts\python.exe -m pip install -r requirements-gpu.txt
) else (
  echo Khong co card NVIDIA - cai torch ban CPU...
  .venv\Scripts\python.exe -m pip install torch --index-url https://download.pytorch.org/whl/cpu
)
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe cli.py info
pause
