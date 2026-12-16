# PyInstaller recipe for the standalone pamtanal-clips. Build with packaging/build.py, on the
# system you build for (PyInstaller cannot cross-compile):
#   Windows  one .exe, no console window (the program attaches to the calling console itself)
#   macOS    "PAMtanal clips.app" (a folder bundle: one-file apps are deprecated on macOS)
#   Linux    one binary with a console: the window without arguments, the command line with them
import re
import sys
from pathlib import Path

HERE = Path(SPECPATH)
ROOT = HERE.parent
VERSION = re.search(r'__version__ = "([^"]+)"', (ROOT / "src" / "pamtanal" / "__init__.py").read_text()).group(1)

a = Analysis(
    [str(HERE / "launcher.py")],
    pathex=[str(ROOT / "src")],
    hiddenimports=["pamtanal.clips_cli", "pamtanal.clips_gui"],
    excludes=["matplotlib", "IPython", "pytest", "scipy", "PIL", "jinja2", "pyarrow", "numexpr", "bottleneck"],
    noarchive=False,
)
pyz = PYZ(a.pure)

if sys.platform == "darwin":
    exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="pamtanal-clips", console=False,
              argv_emulation=False, upx=False)
    coll = COLLECT(exe, a.binaries, a.datas, name="pamtanal-clips", upx=False)
    app = BUNDLE(
        coll,
        name="PAMtanal clips.app",
        bundle_identifier="org.pamtanal.clips",
        version=VERSION,
        info_plist={"CFBundleShortVersionString": VERSION, "NSHighResolutionCapable": True,
                    "LSMinimumSystemVersion": "11.0"},
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        name="pamtanal-clips",
        console=sys.platform != "win32",
        upx=False,
        version=str(HERE / "build" / "version_info.txt") if sys.platform == "win32" else None,
    )
