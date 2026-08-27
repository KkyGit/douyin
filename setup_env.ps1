# Boss Auto - Environment Setup Script
# Usage (in external PowerShell):
#   powershell -ExecutionPolicy Bypass -File .\setup_env.ps1
#
# Steps:
#   1. Fix PowerShell execution policy (CurrentUser = RemoteSigned)
#   2. Download and silently install Miniconda3 to E:\Miniconda3
#   3. Accept conda Terms of Service (required by conda 24.x+)
#   4. Create conda env E:\envs\boss_auto (Python 3.10)
#   5. Install backend Python dependencies (requirements.txt)
#   6. Install frontend npm dependencies (package.json)

$ErrorActionPreference = "Stop"

# Force UTF-8 output to avoid Chinese garbled text
chcp 65001 > $null
$OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

function Write-Step($msg) { Write-Host "`n=== $msg ===" -ForegroundColor Cyan }
function Write-Ok($msg)   { Write-Host "[OK] $msg" -ForegroundColor Green }
function Write-Warn($msg) { Write-Host "[!]  $msg" -ForegroundColor Yellow }

# ────────────────────────────────────────────────────────────
Write-Step "[1/6] Fix PowerShell ExecutionPolicy (CurrentUser = RemoteSigned)"
try { Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser -Force -ErrorAction SilentlyContinue } catch {}
Write-Ok "ExecutionPolicy set (or already Bypass)"

# ────────────────────────────────────────────────────────────
Write-Step "[2/6] Check/Install Miniconda3 to E:\Miniconda3"
$condaExe = "E:\Miniconda3\Scripts\conda.exe"
if (Test-Path $condaExe) {
    Write-Ok "Miniconda already installed"
} else {
    $installer = "$env:TEMP\Miniconda3-latest-Windows-x86_64.exe"
    if (-not (Test-Path $installer)) {
        Write-Host "Downloading Miniconda3 (~80MB)..." -ForegroundColor Yellow
        $ProgressPreference = 'SilentlyContinue'
        Invoke-WebRequest -Uri "https://repo.anaconda.com/miniconda/Miniconda3-latest-Windows-x86_64.exe" `
                          -OutFile $installer
    }
    Write-Host "Silent install to E:\Miniconda3 ..." -ForegroundColor Yellow
    Start-Process -FilePath $installer `
                  -ArgumentList "/InstallationType=JustMe","/RegisterPython=0","/AddToPath=1","/S","/D=E:\Miniconda3" `
                  -Wait
    if (-not (Test-Path $condaExe)) {
        throw "Miniconda install failed, please run $installer manually"
    }
    Write-Ok "Miniconda installed"
}

# ────────────────────────────────────────────────────────────
Write-Step "[3/6] Accept conda Terms of Service (anaconda.org channels)"
& $condaExe tos accept --override-channels --channel https://repo.anaconda.com/pkgs/main
& $condaExe tos accept --override-channels --channel https://repo.anaconda.com/pkgs/r
& $condaExe tos accept --override-channels --channel https://repo.anaconda.com/pkgs/msys2
Write-Ok "conda ToS accepted"

# ────────────────────────────────────────────────────────────
Write-Step "[4/6] Create conda env E:\envs\boss_auto (Python 3.10)"
$envPath = "E:\envs\boss_auto"
$envPython = "$envPath\python.exe"
if (Test-Path $envPython) {
    Write-Ok "Env already exists, skip creation"
} else {
    & $condaExe create --prefix $envPath python=3.10 -y
    if (-not (Test-Path $envPython)) {
        throw "conda env creation failed"
    }
    Write-Ok "conda env created"
}

# ────────────────────────────────────────────────────────────
Write-Step "[5/6] Install backend Python dependencies"
Push-Location "$PSScriptRoot\backend"
try {
    & $envPython -m pip install --upgrade pip
    & $envPython -m pip install -r requirements.txt
    if ($LASTEXITCODE -ne 0) { throw "pip install failed" }
    Write-Ok "Backend deps installed"
} finally {
    Pop-Location
}

# ────────────────────────────────────────────────────────────
Write-Step "[6/6] Install frontend npm dependencies"
Push-Location "$PSScriptRoot\frontend"
try {
    npm install
    if ($LASTEXITCODE -ne 0) { throw "npm install failed" }
    Write-Ok "Frontend deps installed"
} finally {
    Pop-Location
}

# ────────────────────────────────────────────────────────────
Write-Host ""
Write-Host "==========================================" -ForegroundColor Green
Write-Host " Environment setup complete!" -ForegroundColor Green
Write-Host "==========================================" -ForegroundColor Green
Write-Host ""
Write-Host "Start dev servers:"
Write-Host "  Terminal 1 (backend):"
Write-Host "    conda activate E:\envs\boss_auto"
Write-Host "    cd E:\desktop\简历\boss_auto\backend"
Write-Host "    python run.py"
Write-Host ""
Write-Host "  Terminal 2 (frontend):"
Write-Host "    cd E:\desktop\简历\boss_auto\frontend"
Write-Host "    npm run dev"
Write-Host ""
Write-Host "  Open: http://localhost:5173"
Write-Host ""
