# Invoke from nZ_Media in a Python environment with the A9 dependencies.
param([string]$Python='python.exe', [string]$Destination='target/release')
$ErrorActionPreference='Stop'
$root=(Get-Location).Path
& $Python -m PyInstaller --name NZM-Voice --onedir --console --specpath out/a9 --workpath out/a9/work --distpath $Destination --copy-metadata pyworld --hidden-import _cffi_backend --add-data "$root/tools/docviet_voices.json;." --add-data "$root/tools/docviet_a9.py;." --exclude-module scipy --exclude-module onnx --exclude-module onnxruntime --exclude-module matplotlib --exclude-module PIL --exclude-module torch --exclude-module numba --exclude-module piper_tts tools/voice_a9.py
if($LASTEXITCODE -ne 0){throw "Không thể tạo ứng dụng A9"}
