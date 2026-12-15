"""Build the x64 Windows installer from Windows, macOS, or Linux."""

import argparse
import hashlib
import io
from importlib.metadata import distribution
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import urllib.request
import zipfile

import distlib

ROOT = Path(__file__).resolve().parents[1]
PYTHON = "3.13.17"
PYTHON_SHA256 = "9e35319bffedab8b36ad44d8f377cb4f1733bcec257a0b6d04d94f01486ddb38"
BOOTSTRAPPER = "https://go.microsoft.com/fwlink/p/?LinkId=2124703"
APP_ICON = ROOT / "packaging" / "icons" / "app.ico"


def version() -> str:
    ns: dict = {}
    exec((ROOT / "packaging" / "version.py").read_text(encoding="utf-8"), ns)
    return ns["VERSION"]


def download(url, path):
    with urllib.request.urlopen(url, timeout=120) as response, path.open("wb") as out:
        shutil.copyfileobj(response, out)


def build(args, work):
    ver = version()
    payload = work / "client"
    runtime = payload / "runtime"
    runtime.mkdir(parents=True)
    archive = args.python_zip
    if archive is None:
        archive = work / "python.zip"
        download(f"https://www.python.org/ftp/python/{PYTHON}/python-{PYTHON}-embed-amd64.zip", archive)
    if hashlib.sha256(archive.read_bytes()).hexdigest() != PYTHON_SHA256:
        raise ValueError("Windows Python archive checksum mismatch")
    with zipfile.ZipFile(archive) as zipped:
        zipped.extractall(runtime)
    (runtime / "python313._pth").write_text("python313.zip\n.\npackages\n..\n", encoding="ascii")

    packages = runtime / "packages"
    subprocess.run([
        "uv", "pip", "install", "--only-binary=:all:", "--python-version", PYTHON,
        "--python-platform", "x86_64-pc-windows-msvc", "--link-mode", "copy",
        "--target", str(packages), "-r", str(ROOT / "requirements.txt"),
    ], check=True)
    # The webviewpy wheel includes native libraries for all desktop targets.
    for unused in ["darwin", "linux", "win32/x86"]:
        shutil.rmtree(packages / "webviewpy/platform" / unused)
    for scripts in ["bin", "Scripts"]:
        if (packages / scripts).is_dir():
            shutil.rmtree(packages / scripts)
    for name in ["backend", "frontend"]:
        shutil.copytree(ROOT / name, payload / name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))

    # distlib's GUI launcher resolves <launcher_dir> at run time, including paths with spaces.
    dist = distribution("distlib")
    license_file = next(path for path in dist.files if path.name == "LICENSE.txt")
    shutil.copyfile(dist.locate_file(license_file), runtime / "distlib-LICENSE.txt")
    launcher = (Path(distlib.__file__).parent / "w64.exe").read_bytes()
    entry = io.BytesIO()
    with zipfile.ZipFile(entry, "w") as app:
        app.write(ROOT / "packaging/entry.py", "__main__.py")
    (payload / "WowCursor.exe").write_bytes(
        launcher + b"#!<launcher_dir>\\runtime\\pythonw.exe\n" + entry.getvalue()
    )
    if APP_ICON.is_file():
        shutil.copy2(APP_ICON, payload / "app.ico")

    if args.portable:
        output = ROOT / f"dist/WowCursor-{ver}-Windows-x64.zip"
        output.parent.mkdir(exist_ok=True)
        with zipfile.ZipFile(work / output.name, "w", zipfile.ZIP_DEFLATED) as portable:
            for path in payload.rglob("*"):
                if path.is_file():
                    portable.write(path, Path("WowCursor") / path.relative_to(payload))
        shutil.copy2(work / output.name, output)
        print(output)
        return

    bootstrapper = args.webview2_setup or (work / "MicrosoftEdgeWebview2Setup.exe")
    if args.webview2_setup is None:
        download(BOOTSTRAPPER, bootstrapper)
    if not any(path.is_file() for path in payload.rglob("*")):
        raise RuntimeError(f"Windows payload is empty: {payload}")
    outfile = ROOT / f"dist/WowCursor-{ver}-Windows-x64-Setup.exe"
    outfile.parent.mkdir(exist_ok=True)
    switch = "/" if os.name == "nt" else "-"

    def nsis_path(path: Path) -> str:
        # NSIS on Windows expects backslashes; mixed separators break File /r wildcards.
        return str(path.resolve()).replace("/", "\\")

    cmd = [
        "makensis", f"{switch}V2", f"{switch}DPAYLOAD={nsis_path(payload)}",
        f"{switch}DBOOTSTRAPPER={nsis_path(bootstrapper)}",
        f"{switch}DOUTPUT={nsis_path(work / outfile.name)}",
        f"{switch}DVERSION={ver}",
        str(ROOT / "packaging/windows.nsi"),
    ]
    if APP_ICON.is_file():
        cmd.insert(-1, f"{switch}DAPPICON={nsis_path(APP_ICON)}")
    subprocess.run(cmd, check=True)
    shutil.copy2(work / outfile.name, outfile)
    print(outfile)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--portable", action="store_true", help="Build a standalone ZIP for PCs with WebView2")
    parser.add_argument("--python-zip", type=Path, help="Use a cached official Windows embeddable archive")
    parser.add_argument("--webview2-setup", type=Path, help="Use a cached Microsoft Evergreen bootstrapper")
    with tempfile.TemporaryDirectory(prefix="wowcursor-build-") as temp:
        build(parser.parse_args(), Path(temp))
