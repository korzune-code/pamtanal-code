# PyInstaller recipe for the standalone Windows executable: one file, no console window.
# Build with packaging\build_exe.ps1 (it also writes the version resource).
import re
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
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name=f"pamtanal-clips-{VERSION}",
    console=False,
    upx=False,
    version=str(HERE / "build" / "version_info.txt"),
)
