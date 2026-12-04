# -*- mode: python ; coding: utf-8 -*-
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = Path(SPECPATH).resolve().parent
UI = ROOT / "wowcursor" / "ui"

datas = [(str(UI), "ui")]
binaries = []
hiddenimports = [
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "wowcursor",
    "wowcursor.app",
    "wowcursor.input",
    "wowcursor.relay",
    "wowcursor.platforms",
    "wowcursor.platforms.keys",
]

if sys.platform == "darwin":
    hiddenimports += [
        "webview.platforms.cocoa",
        "wowcursor.platforms.mac",
        "objc",
        "Quartz",
        "AppKit",
        "Foundation",
        "WebKit",
    ]
elif sys.platform == "win32":
    hiddenimports += [
        "webview.platforms.edgechromium",
        "webview.platforms.winforms",
        "wowcursor.platforms.windows",
        "clr",
        "clr_loader",
        "pythonnet",
    ]

packages = ["webview", "cryptography", "fastapi", "starlette", "anyio", "websockets"]
if sys.platform == "win32":
    packages += ["clr_loader", "pythonnet"]

for package in packages:
    try:
        pkg_datas, pkg_binaries, pkg_hidden = collect_all(package)
    except Exception:
        continue
    datas += pkg_datas
    binaries += pkg_binaries
    hiddenimports += pkg_hidden

hiddenimports += collect_submodules("uvicorn")
hiddenimports += collect_submodules("pydantic")

block_cipher = None

a = Analysis(
    [str(ROOT / "packaging" / "entry.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=sorted(set(hiddenimports)),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

if sys.platform == "darwin":
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name="WowCursor",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=True,
        console=False,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.zipfiles,
        a.datas,
        strip=False,
        upx=True,
        upx_exclude=[],
        name="WowCursor",
    )
    app = BUNDLE(
        coll,
        name="WowCursor.app",
        icon=None,
        bundle_identifier="com.alverlin.wowcursor",
        info_plist={
            "CFBundleName": "WowCursor",
            "CFBundleDisplayName": "WowCursor",
            "CFBundleShortVersionString": "1.0.0",
            "CFBundleVersion": "1.0.0",
            "NSHighResolutionCapable": True,
            "NSAppleEventsUsageDescription": "WowCursor 需要辅助功能权限以共享键鼠。",
        },
    )
else:
    # Prefer onedir + zip for Windows: fewer SmartScreen false positives than a
    # compressed onefile EXE, and zip downloads more reliably than raw .exe.
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name="WowCursor",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        console=False,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.zipfiles,
        a.datas,
        strip=False,
        upx=False,
        upx_exclude=[],
        name="WowCursor",
    )
