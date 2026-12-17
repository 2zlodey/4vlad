[CmdletBinding()]
param(
    [string]$PiHost = 'rpi@10.114.214.141',
    [string]$IdentityFile = (Join-Path $HOME '.ssh\rpi_scanner_ed25519'),
    [ValidatePattern('^[\w~/.-]+$')][string]$RemoteRepo = '~/4vlad',
    [ValidatePattern('^[\w./-]+$')][string]$Branch,
    [switch]$Build,
    [switch]$AllowDirty
)

$ErrorActionPreference = 'Stop'
if (-not (Test-Path $IdentityFile)) {
    throw "SSH identity not found: $IdentityFile"
}

$repoRoot = (& git -C $PSScriptRoot rev-parse --show-toplevel).Trim()
if ($LASTEXITCODE -ne 0) { throw 'Not inside a git repository.' }
if (-not $Branch) { $Branch = (& git -C $repoRoot rev-parse --abbrev-ref HEAD).Trim() }
if ($Branch -eq 'HEAD') { throw 'Detached HEAD: pass -Branch explicitly.' }

# The Pi pulls from origin, so local work that is not pushed would be silently missing there.
$dirty = & git -C $repoRoot status --porcelain
if ($dirty -and -not $AllowDirty) {
    throw "Uncommitted local changes are not deployed by git; commit and push, or pass -AllowDirty.`n$($dirty -join "`n")"
}
& git -C $repoRoot fetch -q origin $Branch
if ($LASTEXITCODE -ne 0) { throw "git fetch origin $Branch failed" }
$localHead = (& git -C $repoRoot rev-parse $Branch).Trim()
$originHead = (& git -C $repoRoot rev-parse "origin/$Branch").Trim()
if ($localHead -ne $originHead) {
    throw "Local $Branch ($($localHead.Substring(0, 7))) differs from origin/$Branch ($($originHead.Substring(0, 7))); push or pull first."
}

$ssh = (Get-Command ssh -ErrorAction Stop).Source
$sshOptions = @('-i', $IdentityFile, '-o', 'IdentitiesOnly=yes', '-o', 'ConnectTimeout=10',
    '-o', 'ServerAliveInterval=5', '-o', 'ServerAliveCountMax=2')

$update = "set -e; cd $RemoteRepo; git fetch -q origin; git checkout -q $Branch; git pull -q --ff-only origin $Branch; git rev-parse HEAD"
$remoteHead = (& $ssh @sshOptions $PiHost $update | Select-Object -Last 1).Trim()
if ($LASTEXITCODE -ne 0) { throw "Update on $PiHost failed with exit code $LASTEXITCODE" }
if ($remoteHead -ne $originHead) {
    throw "Pi is at $remoteHead, expected $originHead"
}
Write-Host "Pi $PiHost is at $Branch $($remoteHead.Substring(0, 7))"

if ($Build) {
    # -tt lets sudo/apt in the build helper prompt on first use.
    & $ssh @sshOptions '-tt' $PiHost "cd $RemoteRepo/scanner_node && sh devtools/build_remote_hardware.sh --build-only"
    if ($LASTEXITCODE -ne 0) { throw "Pi build failed with exit code $LASTEXITCODE" }
}
