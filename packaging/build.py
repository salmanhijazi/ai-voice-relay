"""Build the release of AI Voice Relay for the system this runs on.

On Windows, produces in ``dist/``:
    AIVoiceRelay/                          the app folder (AIVoiceRelay.exe and its files)
    AIVoiceRelay-<version>-portable.zip    that folder, zipped, for use without installing
    AIVoiceRelay-<version>-setup.exe       the installer (needs Inno Setup 6)

On macOS (untested; no workflow runs this yet):
    AIVoiceRelay.app                       the app, not signed by an Apple developer account
    AIVoiceRelay-<version>-macos-<cpu>.dmg the app and a shortcut to Applications

Usage, from the repository root with the dev environment active:
    pip install -e ".[build]"
    python packaging/build.py

The app is built as a folder rather than a single self-extracting exe: it starts
faster and is far less likely to be flagged by antivirus heuristics, which matters
for an app that listens for hotkeys and sends keystrokes.
"""

from __future__ import annotations

import argparse
import os
import platform
import plistlib
import re
import shutil
import subprocess
import sys
from pathlib import Path

import voicerelay
from voicerelay.autostart import LAUNCH_AGENT_LABEL as BUNDLE_ID
from voicerelay.engine import State
from voicerelay.icons import draw_icon

ROOT = Path(__file__).resolve().parent.parent
PACKAGING = ROOT / "packaging"
BUILD = ROOT / "build"
DIST = ROOT / "dist"
APP_NAME = "AI Voice Relay"  # shown to users
EXE_NAME = "AIVoiceRelay"  # file and folder names: no spaces

ICON_SIZES = [16, 20, 24, 32, 40, 48, 64, 128, 256]
INNO_SETUP_PATHS = [
    Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "Inno Setup 6" / "ISCC.exe",
    Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Inno Setup 6" / "ISCC.exe",
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe",
]


def write_icon(path: Path) -> None:
    draw_icon(State.READY, 256).save(path, sizes=[(size, size) for size in ICON_SIZES])


def write_version_info(path: Path, version: str) -> None:
    """Windows file properties (Details tab) for AIVoiceRelay.exe, in PyInstaller's format."""
    numbers = [int(n) for n in re.findall(r"\d+", version)[:4]]
    numbers += [0] * (4 - len(numbers))
    version_tuple = tuple(numbers)
    strings = {
        "CompanyName": "AI Voice Relay contributors",
        "FileDescription": APP_NAME,
        "FileVersion": version,
        "InternalName": EXE_NAME,
        "LegalCopyright": "MIT License",
        "OriginalFilename": f"{EXE_NAME}.exe",
        "ProductName": APP_NAME,
        "ProductVersion": version,
    }
    string_structs = ",\n          ".join(f"StringStruct({k!r}, {v!r})" for k, v in strings.items())
    path.write_text(
        f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={version_tuple}, prodvers={version_tuple}, mask=0x3F, flags=0x0,
                    OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
          {string_structs}])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])]),
  ],
)
""",
        encoding="utf-8",
    )


def build_app(icon: Path, version_file: Path) -> Path:
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            "--windowed",  # no console window
            "--name", EXE_NAME,
            "--icon", str(icon),
            "--version-file", str(version_file),
            # uiautomation ships native DLLs that PyInstaller can't discover on its own.
            "--collect-all", "uiautomation",
            # Backends chosen at runtime by platform, invisible to PyInstaller's import scan.
            "--hidden-import", "pynput.keyboard._win32",
            "--hidden-import", "pynput.mouse._win32",
            "--hidden-import", "pystray._win32",
            "--distpath", str(DIST),
            "--workpath", str(BUILD / "pyinstaller"),
            "--specpath", str(BUILD),
            str(PACKAGING / "launcher.py"),
        ],
        check=True,
    )  # fmt: skip
    return DIST / EXE_NAME


def find_inno_setup() -> Path | None:
    found = shutil.which("iscc")
    if found:
        return Path(found)
    return next((path for path in INNO_SETUP_PATHS if path.exists()), None)


def build_installer(iscc: Path, app_dir: Path, icon: Path, version: str) -> Path:
    subprocess.run(
        [
            str(iscc),
            "/Q",
            f"/DAppVersion={version}",
            f"/DSourceDir={app_dir}",
            f"/DOutputDir={DIST}",
            f"/DIconFile={icon}",
            str(PACKAGING / "installer.iss"),
        ],
        check=True,
    )
    return DIST / f"{EXE_NAME}-{version}-setup.exe"


def build_mac_app(icon: Path, version: str) -> Path:
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            "--windowed",  # makes a .app
            "--name", EXE_NAME,
            "--icon", str(icon),
            "--osx-bundle-identifier", BUNDLE_ID,
            # Backends chosen at runtime by platform, invisible to PyInstaller's import scan.
            "--hidden-import", "pynput.keyboard._darwin",
            "--hidden-import", "pynput.mouse._darwin",
            "--hidden-import", "pystray._darwin",
            "--distpath", str(DIST),
            "--workpath", str(BUILD / "pyinstaller"),
            "--specpath", str(BUILD),
            str(PACKAGING / "launcher.py"),
        ],
        check=True,
    )  # fmt: skip
    app = DIST / f"{EXE_NAME}.app"
    info_path = app / "Contents" / "Info.plist"
    info = plistlib.loads(info_path.read_bytes())
    info |= {
        "CFBundleDisplayName": APP_NAME,
        "CFBundleShortVersionString": version,
        "CFBundleVersion": version,
        "LSUIElement": True,  # menu bar only, no Dock icon
    }
    info_path.write_bytes(plistlib.dumps(info))
    # Editing Info.plist breaks PyInstaller's placeholder ("ad hoc") signature, so redo it.
    subprocess.run(["codesign", "--force", "--deep", "--sign", "-", str(app)], check=True)
    return app


def build_dmg(app: Path, version: str) -> Path:
    contents = BUILD / "dmg"
    shutil.rmtree(contents, ignore_errors=True)
    contents.mkdir()
    shutil.copytree(app, contents / app.name, symlinks=True)
    (contents / "Applications").symlink_to("/Applications")
    dmg = DIST / f"{EXE_NAME}-{version}-macos-{platform.machine()}.dmg"
    subprocess.run(
        ["hdiutil", "create", "-volname", APP_NAME, "-srcfolder", str(contents), "-format", "UDZO", "-ov", str(dmg)],
        check=True,
    )
    return dmg


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--require-installer", action="store_true", help="fail if Inno Setup isn't installed")
    args = parser.parse_args()

    if sys.platform not in ("win32", "darwin"):
        sys.exit("There's no release build for this system yet.")
    version = voicerelay.__version__
    BUILD.mkdir(exist_ok=True)
    shutil.rmtree(DIST, ignore_errors=True)

    if sys.platform == "darwin":
        icon = BUILD / "voicerelay.icns"
        draw_icon(State.READY, 1024).save(icon)
        print(f"Disk image: {build_dmg(build_mac_app(icon, version), version)}")
        return

    icon = BUILD / "voicerelay.ico"
    version_file = BUILD / "version_info.txt"
    write_icon(icon)
    write_version_info(version_file, version)

    app_dir = build_app(icon, version_file)
    portable = shutil.make_archive(str(DIST / f"{EXE_NAME}-{version}-portable"), "zip", DIST, EXE_NAME)
    print(f"Portable zip: {portable}")

    iscc = find_inno_setup()
    if iscc is None:
        message = "Inno Setup 6 not found, so no installer was built (https://jrsoftware.org/isinfo.php)."
        if args.require_installer:
            sys.exit(message)
        print(message)
        return
    print(f"Installer:    {build_installer(iscc, app_dir, icon, version)}")


if __name__ == "__main__":
    main()
