[CmdletBinding()]
param(
    [string]$BrainKitPath = (Join-Path $HOME "src\brain-kit"),
    [string]$LeanPath = (Join-Path $HOME "src\aidlc-lean"),
    [switch]$SkipTests,
    [switch]$SkipBuild
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$releaseScript = Join-Path $Root "scripts\release.sh"
$releaseSource = Get-Content $releaseScript -Raw
$releasePin = [regex]::Match($releaseSource, 'BRAINKIT_COMMIT="\$\{BRAINKIT_COMMIT:-([0-9a-f]{40})\}"')
if (-not $releasePin.Success) { throw "Cannot read BRAINKIT_COMMIT from $releaseScript." }
$BrainKitCommit = if ($env:BRAINKIT_COMMIT) { $env:BRAINKIT_COMMIT } else { $releasePin.Groups[1].Value }
$neededVersion = [regex]::Match((Get-Content (Join-Path $Root "backend\core\bk.py") -Raw), 'VERSION_NEEDED = "([0-9a-f]+)"')
if (-not $neededVersion.Success) { throw "Cannot read bk.VERSION_NEEDED." }

function Require-Command([string]$Name) {
    $cmd = Get-Command $Name -ErrorAction SilentlyContinue
    if (-not $cmd) { throw "Cannot find $Name. Install it and reopen PowerShell." }
    return $cmd.Source
}

function Resolve-GitCommit([string]$Repository, [string]$Revision, [string]$Label) {
    $resolved = (& $git -C $Repository rev-parse --verify "$Revision^{commit}").Trim()
    if ($LASTEXITCODE -ne 0 -or -not $resolved) { throw "$Label commit $Revision is unavailable in $Repository." }
    return $resolved
}

function Export-GitTree([string]$Repository, [string]$Commit, [string]$Destination) {
    $archive = Join-Path $stage ([IO.Path]::GetRandomFileName() + ".zip")
    & $git -C $Repository archive --format=zip "--output=$archive" $Commit
    if ($LASTEXITCODE -ne 0) { throw "git archive failed for $Commit." }
    New-Item -ItemType Directory -Path $Destination -Force | Out-Null
    Expand-Archive -Path $archive -DestinationPath $Destination -Force
    Remove-Item $archive -Force
}

$python = Require-Command "python"
$git = Require-Command "git"
$pythonVersion = & $python -c "import sys; print('.'.join(map(str, sys.version_info[:3])))"
& $python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 8) else 1)"
if ($LASTEXITCODE -ne 0) { throw "Python 3.8 or newer is required. Found $pythonVersion." }
Write-Host "Python ${pythonVersion}: $python"
Write-Host "Git: $git"

$brainKit = Resolve-Path $BrainKitPath -ErrorAction SilentlyContinue
$lean = Resolve-Path $LeanPath -ErrorAction SilentlyContinue
if (-not $brainKit -or -not (Test-Path (Join-Path $brainKit "brainkit\__init__.py"))) {
    throw "brain-kit was not found at $BrainKitPath. Clone the documented brain-kit repository first."
}
if (-not $lean -or -not (Test-Path (Join-Path $lean "install.sh"))) {
    throw "AI-DLC Lean was not found at $LeanPath. Clone the documented aidlc-lean repository first."
}

$brainCommit = Resolve-GitCommit $brainKit.Path $BrainKitCommit "brain-kit"
$needed = $neededVersion.Groups[1].Value
& $git -C $brainKit.Path merge-base --is-ancestor $needed $brainCommit
if ($LASTEXITCODE -ne 0) {
    throw "brain-kit $brainCommit is not $needed or newer, which this app needs (bk.VERSION_NEEDED)."
}
$leanCommit = (& $git -C $brainKit.Path rev-parse "$brainCommit`:vendor/aidlc-lean").Trim()
if ($LASTEXITCODE -ne 0 -or -not $leanCommit) { throw "brain-kit $brainCommit does not pin AI-DLC Lean." }
$leanCommit = Resolve-GitCommit $lean.Path $leanCommit "AI-DLC Lean"
Write-Host "Using pinned brain-kit $brainCommit and AI-DLC Lean $leanCommit"

$stage = Join-Path ([IO.Path]::GetTempPath()) ("brain-windows-" + [guid]::NewGuid().ToString("N"))
try {
    New-Item -ItemType Directory -Path $stage -Force | Out-Null
    $kitStage = Join-Path $stage "brain-kit"
    $leanStage = Join-Path $stage "aidlc-lean"
    Export-GitTree $brainKit.Path $brainCommit $kitStage
    Export-GitTree $lean.Path $leanCommit $leanStage

    $vendor = Join-Path $Root "vendor"
    $target = Join-Path $vendor "brain-kit"
    New-Item -ItemType Directory -Path $vendor -Force | Out-Null
    if (Test-Path $target) { Remove-Item $target -Recurse -Force }
    Move-Item $kitStage $vendor
    $targetLean = Join-Path $target "vendor\aidlc-lean"
    if (Test-Path $targetLean) { Remove-Item $targetLean -Recurse -Force }
    New-Item -ItemType Directory -Path (Split-Path $targetLean) -Force | Out-Null
    Move-Item $leanStage $targetLean
}
finally {
    if (Test-Path $stage) { Remove-Item $stage -Recurse -Force }
}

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
    (Join-Path $Root "backend\core\win32.py") `
    (Join-Path $Root "backend\core\process.py") `
    (Join-Path $Root "backend\core\brain_win.py") `
    (Join-Path $Root "backend\core\leaninstall.py") `
    (Join-Path $Root "backend\core\crewcheck.py") `
    (Join-Path $Root "backend\core\tokens.py") `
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
Write-Host "The ignored vendor/brain-kit was assembled from the release pins, not from checkout HEAD."
Write-Host "Next: KiroCrew > Apps > Discover > Sources > Install local directory. Select the directory above."
Write-Host "Review the trust prompt, then choose Enable and allow chat control on the app page."
