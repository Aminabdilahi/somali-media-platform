# Build the Windows executable bundle and the portable USB distribution.
# Run in PowerShell on Windows 10/11 with Python 3.10+ (python.org build) installed:
#   powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1
# Optionally pass -LinuxBundle <path> to include a Linux bundle built elsewhere.
param(
    [string]$Python = "py",
    [string]$LinuxBundle = "",
    [string]$SignCert = ""          # optional: thumbprint of a code-signing certificate
)
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")

if (-not (Test-Path ".venv-build")) {
    if ($Python -eq "py") { & py -3 -m venv .venv-build } else { & $Python -m venv .venv-build }
}
$venvPy = Join-Path ".venv-build" "Scripts\python.exe"
& $venvPy -m pip install --upgrade pip
& $venvPy -m pip install -r requirements-dev.txt
if ($LASTEXITCODE -ne 0) { throw "dependency installation failed" }

& $venvPy -m pytest -q
if ($LASTEXITCODE -ne 0) { throw "tests failed" }

& $venvPy -m PyInstaller --noconfirm --clean --distpath dist --workpath build\pyinstaller packaging\snapcast.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

if ($SignCert) {
    # Authenticode-sign the executables (requires the Windows SDK's signtool.exe).
    foreach ($exe in @("dist\SnapCast\SnapCast.exe", "dist\SnapCast\snapcast-cli.exe")) {
        & signtool.exe sign /sha1 $SignCert /fd SHA256 /tr http://timestamp.digicert.com /td SHA256 $exe
        if ($LASTEXITCODE -ne 0) { throw "signing $exe failed" }
    }
}

$mpArgs = @("packaging\make_portable.py", "--bundle", "windows=dist\SnapCast", "--zip")
if ($LinuxBundle) { $mpArgs += @("--bundle", "linux=$LinuxBundle") }
& $venvPy @mpArgs
if ($LASTEXITCODE -ne 0) { throw "make_portable failed" }

Write-Host ""
Write-Host "Windows bundle:        dist\SnapCast\SnapCast.exe"
Write-Host "Portable distribution: dist\SnapCast-USB\  (copy its contents to the USB drive)"
