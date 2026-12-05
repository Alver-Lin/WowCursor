# macOS desktop bundle. Windows uses build_windows.py and NSIS.
import ssl
from pathlib import Path
from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).resolve().parent
VERSION = (Path(SPECPATH) / "version.py").read_text(encoding="utf-8")
ns = {}
exec(VERSION, ns)
APP_VERSION = ns["VERSION"]
ICON = ROOT / "packaging" / "icons" / "app.icns"
datas = [(str(ROOT / "frontend"), "frontend")]

# Some Python distributions load this file from beside ssl.py when creating
# an SSLContext. Preserve it at the same relative path in the frozen runtime.
rejected_cas = Path(ssl.__file__).with_name("codex-rejected-cas.pem")
if rejected_cas.is_file():
    datas.append((str(rejected_cas), "."))

a = Analysis(
    [str(ROOT / "packaging" / "entry.py")],
    pathex=[str(ROOT)],
    datas=datas,
    hiddenimports=["webview.platforms.cocoa", *collect_submodules("uvicorn")],
    excludes=["backend.platforms.windows", "webviewpy", "webview.platforms.winforms"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="WowCursor",
    console=False,
    upx=False,
    icon=str(ICON) if ICON.is_file() else None,
)
files = COLLECT(exe, a.binaries, a.datas, name="WowCursor", upx=False)
app = BUNDLE(
    files,
    name="WowCursor.app",
    icon=str(ICON) if ICON.is_file() else None,
    bundle_identifier="com.alverlin.wowcursor",
    info_plist={
        "CFBundleDisplayName": "WowCursor",
        "CFBundleName": "WowCursor",
        "CFBundleShortVersionString": APP_VERSION,
        "CFBundleVersion": APP_VERSION,
        "NSHighResolutionCapable": True,
        "NSLocalNetworkUsageDescription": "WowCursor 通过局域网连接已配对的电脑以共享键盘和鼠标。",
    },
)
