# -*- mode: python ; coding: utf-8 -*-
# Đóng gói nZ_CaptionVideo thành thư mục chạy độc lập (PyInstaller, onedir).
#   python -m PyInstaller packaging/nZ_CaptionVideo.spec --noconfirm --distpath dist --workpath build
import os
import sys

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
sys.path.insert(0, ROOT)
from nzcap.config import APP_VERSION  # noqa: E402

datas = [(os.path.join(ROOT, "assets"), "assets")]
datas += collect_data_files("faster_whisper")          # mô hình VAD silero (.onnx)
datas += collect_data_files("demucs")                  # cấu hình mô hình htdemucs
datas += collect_data_files("imageio_ffmpeg")          # ffmpeg.exe (có libass + NVENC)
datas += collect_data_files("transformers", include_py_files=False)

binaries = collect_dynamic_libs("ctranslate2")

hiddenimports = []
hiddenimports += collect_submodules("demucs")
hiddenimports += collect_submodules("transformers.models.audio_spectrogram_transformer")
hiddenimports += ["julius", "einops", "sphn", "lameenc", "nzcap.gui.main_window"]

EXCLUDES = [
    "tkinter", "matplotlib", "IPython", "jupyter", "notebook", "pytest",
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick",
    "PySide6.QtWebChannel", "PySide6.QtPdf", "PySide6.QtPdfWidgets", "PySide6.Qt3DCore",
    "PySide6.Qt3DRender", "PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.QtQuick3D",
    "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtQuickWidgets", "PySide6.QtDesigner",
    "PySide6.QtBluetooth", "PySide6.QtLocation", "PySide6.QtPositioning", "PySide6.QtSensors",
    "PySide6.QtSerialPort", "PySide6.QtWebSockets", "PySide6.QtTextToSpeech", "PySide6.QtSql",
    "torch.utils.tensorboard", "torchvision", "torchaudio",
    "kernels",   # gói phụ của transformers, không dùng; đóng gói vào sẽ lỗi thiếu dữ liệu
]

a = Analysis(
    [os.path.join(ROOT, "app.py")],
    pathex=[ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=EXCLUDES,
    noarchive=False,
)
pyz = PYZ(a.pure)

# thông tin phiên bản hiện trong Thuộc tính của file .exe
from PyInstaller.utils.win32.versioninfo import (FixedFileInfo, StringFileInfo, StringStruct,  # noqa: E402
                                                 StringTable, VarFileInfo, VarStruct, VSVersionInfo)
_v = tuple(int(x) for x in APP_VERSION.split(".")) + (0,)
version_info = VSVersionInfo(
    ffi=FixedFileInfo(filevers=_v, prodvers=_v),
    kids=[
        StringFileInfo([StringTable("040904B0", [
            StringStruct("ProductName", "nZ_CaptionVideo"),
            StringStruct("FileDescription", "nZ_CaptionVideo - phu de tu dong cho video"),
            StringStruct("FileVersion", APP_VERSION),
            StringStruct("ProductVersion", APP_VERSION),
            StringStruct("OriginalFilename", "nZ_CaptionVideo.exe"),
            StringStruct("InternalName", "nZ_CaptionVideo"),
        ])]),
        VarFileInfo([VarStruct("Translation", [1033, 1200])]),
    ],
)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="nZ_CaptionVideo",
    icon=os.path.join(ROOT, "assets", "icon.ico"),
    console=False,
    version=version_info,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="nZ_CaptionVideo")
