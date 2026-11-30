[CmdletBinding()]
param(
    [string]$BrainKitPath = (Join-Path $HOME "brain-kit"),
    [switch]$SkipTests,
    [switch]$SkipBuild
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path

function Require-Command([string]$Name) {
    $cmd = Get-Command $Name -ErrorAction SilentlyContinue
    if (-not $cmd) { throw "Cannot find $Name. Install it and reopen PowerShell." }
    return $cmd.Source
}

$python = Require-Command "python"
$git = Require-Command "git"
$pythonVersion = & $python -c "import sys; print('.'.join(map(str, sys.version_info[:3])))"
& $python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 8) else 1)"
if ($LASTEXITCODE -ne 0) { throw "Python 3.8 or newer is required. Found $pythonVersion." }
Write-Host "Python ${pythonVersion}: $python"
Write-Host "Git: $git"

$brainKit = Resolve-Path $BrainKitPath -ErrorAction SilentlyContinue
if (-not $brainKit -or -not (Test-Path (Join-Path $brainKit "brainkit\__init__.py"))) {
    throw "brain-kit was not found at $BrainKitPath. Clone it with submodules before running this script."
}
if (-not (Test-Path (Join-Path $brainKit "vendor\aidlc-lean\install.sh"))) {
    throw "brain-kit is missing AI-DLC Lean. Run 'git submodule update --init --recursive' in $BrainKitPath."
}

$vendor = Join-Path $Root "vendor\brain-kit"
New-Item -ItemType Directory -Path $vendor -Force | Out-Null
Write-Host "Copying brain-kit into the local app package: $vendor"
& robocopy $brainKit.Path $vendor /E /XD .git tests __pycache__ /XF *.pyc /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -gt 7) { throw "robocopy failed with exit code $LASTEXITCODE." }

if (-not $SkipBuild) {
    $node = Require-Command "node"
    $npm = Require-Command "npm"
    $nodeMajor = [int](& $node -p "process.versions.node.split('.')[0]")
    if ($nodeMajor -lt 22) { throw "Node.js 22 or newer is required." }
    Push-Location (Join-Path $Root "ui")
    try {
        Write-Host "Installing UI dependencies"
        & $npm ci --no-audit --no-fund
        if ($LASTEXITCODE -ne 0) { throw "npm ci failed." }
        if (-not $SkipTests) {
            & $npm run typecheck
            if ($LASTEXITCODE -ne 0) { throw "UI typecheck failed." }
            & $npm run test
            if ($LASTEXITCODE -ne 0) { throw "UI tests failed." }
        }
        & $npm run build
        if ($LASTEXITCODE -ne 0) { throw "UI build failed." }
    }
    finally {
        Pop-Location
    }
}

$dist = Join-Path $Root "ui\dist\index.mjs"
if (-not (Test-Path $dist)) { throw "$dist is missing. Build the UI without -SkipBuild." }
& $python -m py_compile `
    (Join-Path $Root "backend\core\filelock.py") `
    (Join-Path $Root "backend\core\secure.py") `
    (Join-Path $Root "backend\core\process.py") `
    (Join-Path $Root "backend\core\constants.py") `
    (Join-Path $Root "backend\core\picker.py") `
    (Join-Path $Root "backend\core\importer.py") `
    (Join-Path $Root "backend\core\family.py") `
    (Join-Path $Root "backend\core\team\setup.py") `
    (Join-Path $Root "backend\core\team\signerproc.py") `
    (Join-Path $Root "backend\core\team\patrol_reply.py")
if ($LASTEXITCODE -ne 0) { throw "Python compile checks failed." }

Write-Host ""
Write-Host "Windows app directory is ready: $Root" -ForegroundColor Green
Write-Host "Next: KiroCrew > Apps > Discover > Sources > Install local directory. Select the directory above."
Write-Host "Review the trust prompt, then choose Enable and allow chat control on the app page."
