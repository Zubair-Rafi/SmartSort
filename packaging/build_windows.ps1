param(
    [switch]$Clean
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Push-Location $root
try {
    python -m pip install --disable-pip-version-check -r requirements-build.txt
    if ($Clean) {
        Remove-Item -Recurse -Force build, dist -ErrorAction SilentlyContinue
    }
    python -m PyInstaller --noconfirm --clean packaging/smartsort_windows.spec
    Write-Host "Built: dist\SmartSort\SmartSort.exe"
}
finally {
    Pop-Location
}
