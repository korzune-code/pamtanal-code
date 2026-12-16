# Build dist\pamtanal-clips-<version>.exe (Windows, one file, no Python needed to run it).
#     powershell -ExecutionPolicy Bypass -File packaging\build_exe.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$version = (Select-String -Path src\pamtanal\__init__.py -Pattern '__version__ = "([^"]+)"').Matches[0].Groups[1].Value
$parts = ($version.Split(".") + @("0", "0", "0", "0"))[0..3] -join ", "
New-Item -ItemType Directory -Force packaging\build | Out-Null
@"
VSVersionInfo(
  ffi=FixedFileInfo(filevers=($parts), prodvers=($parts)),
  kids=[StringFileInfo([StringTable('040904B0', [
    StringStruct('CompanyName', 'The PAMtanal authors'),
    StringStruct('FileDescription', 'PAMtanal clips: fixed-length clips from the PAMtanal dataset'),
    StringStruct('FileVersion', '$version'),
    StringStruct('InternalName', 'pamtanal-clips'),
    StringStruct('LegalCopyright', 'MIT License'),
    StringStruct('OriginalFilename', 'pamtanal-clips-$version.exe'),
    StringStruct('ProductName', 'pamtanal-clips'),
    StringStruct('ProductVersion', '$version')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])]
)
"@ | Set-Content -Encoding ascii packaging\build\version_info.txt  # no BOM: PyInstaller evaluates this text

uv sync --group build
uv run pyinstaller --noconfirm --clean --workpath packaging\build\work --distpath dist packaging\pamtanal-clips.spec
$exe = Get-Item "dist\pamtanal-clips-$version.exe"
$hash = (Get-FileHash $exe -Algorithm SHA256).Hash.ToLower()
"$hash  $($exe.Name)" | Set-Content -Encoding ascii "dist\pamtanal-clips-$version.exe.sha256"
"{0}  {1:N1} MB  sha256 {2}" -f $exe.Name, ($exe.Length / 1MB), $hash
