# -*- mode: python ; coding: utf-8 -*-
import os
from PyInstaller.utils.hooks import collect_all

datas = [(os.path.abspath('skydive-swift.ico'), '.'),
         (os.path.abspath('assets/alpine.png'), 'assets'),
         (os.path.abspath('assets/release.pub'), 'assets'),
         (os.path.abspath('assets/flags'), 'assets/flags')]
binaries = []
hiddenimports = []
tmp_ret = collect_all('speech_recognition')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
# Google Web Speech uses FLAC. The offline engine is Whisper, not PocketSphinx.
datas = [(src, dest) for src, dest in datas if 'pocketsphinx-data' not in src]
tmp_ret = collect_all('pyttsx3')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('sounddevice')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
# Direct in-process model execution ("inference": "direct") needs the
# llama_cpp package plus its native DLLs (llama.dll, mtmd.dll, ggml*.dll).
tmp_ret = collect_all('llama_cpp')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
for pkg in ('faster_whisper', 'ctranslate2', 'tokenizers', 'av', 'onnxruntime'):
    try:
        tmp_ret = collect_all(pkg)
        datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
    except Exception:
        pass


a = Analysis(
    ['agent.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # drop packages that are never imported at runtime to shrink the exe
    excludes=[
        'cv2', 'pocketsphinx',
        'matplotlib', 'scipy', 'pandas', 'pytest', 'setuptools', 'pip',
        'wheel', 'pydoc', 'lib2to3', 'pydoc_data',
        'xmlrpc', 'tkinter.test', 'concurrent.test',
        'multiprocessing.dummy', 'pywin.test',
    ],
    noarchive=False,
    optimize=0,  # Keep --selftest assertions active in the executable.
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='skydive-mini',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='skydive-swift.ico',
)
