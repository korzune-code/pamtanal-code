"""Build the standalone pamtanal-clips for the platform this runs on, test it, and package it.

    uv run --group build python packaging/build.py

Writes to dist/release/:
    Windows  pamtanal-clips-<version>-windows-x64.exe
    macOS    pamtanal-clips-<version>-macos-<arch>.zip      ("PAMtanal clips.app" inside)
    Linux    pamtanal-clips-<version>-linux-<arch>.tar.gz   (the pamtanal-clips binary inside)
and SHA256SUMS-<platform>.txt. PyInstaller cannot cross-compile: build each one on its own
system (the GitHub workflow does it on every tag).

Before packaging, the built program is run on a small synthetic package (tests/conftest.py) in
command-line mode, and the clip table it writes is checked: this proves the bundle carries
pandas, numpy and libsndfile. The window itself is not opened here.
"""

from __future__ import annotations

import hashlib
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
VERSION = re.search(r'__version__ = "([^"]+)"', (ROOT / "src" / "pamtanal" / "__init__.py").read_text()).group(1)
DIST = ROOT / "dist"
RELEASE = DIST / "release"
WORK = HERE / "build"
MACOS_APP = "PAMtanal clips.app"


def platform_tag() -> str:
    m = platform.machine().lower()
    arch = {"amd64": "x64", "x86_64": "x86_64", "arm64": "arm64", "aarch64": "aarch64"}.get(m, m)
    if sys.platform == "win32":
        return f"windows-{arch}"
    if sys.platform == "darwin":
        return f"macos-{'arm64' if arch == 'arm64' else 'x86_64'}"
    return f"linux-{arch}"


def windows_version_file() -> None:
    parts = ", ".join((VERSION.split(".") + ["0"] * 4)[:4])
    (WORK / "version_info.txt").write_text(
        f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers=({parts}), prodvers=({parts})),
  kids=[StringFileInfo([StringTable('040904B0', [
    StringStruct('CompanyName', 'The PAMtanal authors'),
    StringStruct('FileDescription', 'PAMtanal clips: fixed-length clips from the PAMtanal dataset'),
    StringStruct('FileVersion', '{VERSION}'),
    StringStruct('InternalName', 'pamtanal-clips'),
    StringStruct('LegalCopyright', 'MIT License'),
    StringStruct('OriginalFilename', 'pamtanal-clips.exe'),
    StringStruct('ProductName', 'pamtanal-clips'),
    StringStruct('ProductVersion', '{VERSION}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])]
)
""",
        encoding="ascii",
    )


def pyinstaller() -> Path:
    """Run PyInstaller; return the program to execute for the smoke test."""
    WORK.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        windows_version_file()
    out = DIST / "pyinstaller"
    shutil.rmtree(out, ignore_errors=True)
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            "--workpath",
            str(WORK / "work"),
            "--distpath",
            str(out),
            str(HERE / "pamtanal-clips.spec"),
        ],
        check=True,
    )
    if sys.platform == "win32":
        return out / "pamtanal-clips.exe"
    if sys.platform == "darwin":
        return out / MACOS_APP / "Contents" / "MacOS" / "pamtanal-clips"
    return out / "pamtanal-clips"


def smoke_test(program: Path) -> None:
    sys.path.insert(0, str(ROOT / "tests"))
    from conftest import build_package

    with tempfile.TemporaryDirectory() as tmp:
        pkg = build_package(Path(tmp) / "pkg")
        out = Path(tmp) / "out"
        r = subprocess.run([str(program), str(pkg), str(out)], timeout=300)
        rows = (out / "clips.csv").read_text(encoding="utf-8").count("\n") - 1 if (out / "clips.csv").exists() else 0
        audio = len(list((out / "audio").rglob("*.flac"))) if (out / "audio").exists() else 0
        if r.returncode != 0 or rows != 25 or audio != 25:
            sys.exit(
                f"smoke test failed: exit {r.returncode}, {rows} rows in clips.csv, {audio} audio clips (want 25, 25)"
            )
        bad = subprocess.run([str(program), tmp, str(Path(tmp) / "x")], timeout=120)
        if bad.returncode != 2:
            sys.exit(f"smoke test failed: a folder without a package should exit 2, got {bad.returncode}")
    print("smoke test passed: 25 clips with audio, and exit 2 on a folder that is not a package")


def package(tag: str) -> Path:
    RELEASE.mkdir(parents=True, exist_ok=True)
    built = DIST / "pyinstaller"
    stem = f"pamtanal-clips-{VERSION}-{tag}"
    if sys.platform == "win32":
        target = RELEASE / f"{stem}.exe"
        shutil.copy2(built / "pamtanal-clips.exe", target)
    elif sys.platform == "darwin":
        target = RELEASE / f"{stem}.zip"
        target.unlink(missing_ok=True)
        # ditto keeps the symlinks and attributes an .app needs; zipfile would break them
        subprocess.run(
            ["ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", str(built / MACOS_APP), str(target)], check=True
        )
    else:
        target = RELEASE / f"{stem}.tar.gz"
        with tarfile.open(target, "w:gz") as tar:  # a tarball keeps the executable bit
            tar.add(built / "pamtanal-clips", arcname=f"{stem}/pamtanal-clips")
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    (RELEASE / f"SHA256SUMS-{tag}.txt").write_text(f"{digest}  {target.name}\n", encoding="ascii")
    print(f"{target.name}  {target.stat().st_size / 2**20:.1f} MB  sha256 {digest}")
    return target


def main() -> None:
    tag = platform_tag()
    print(f"pamtanal-clips {VERSION} for {tag}")
    program = pyinstaller()
    smoke_test(program)
    package(tag)


if __name__ == "__main__":
    main()
