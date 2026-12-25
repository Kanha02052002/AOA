# Removes AoA. Stops first if a session's changes cannot be undone.
param(
    [string]$Prefix = (Join-Path $env:LOCALAPPDATA 'Programs\AoA'),
    [switch]$Purge,   # Also remove settings and logs.
    [switch]$NoShell
)
$ErrorActionPreference = 'Stop'

$launcher = Join-Path $Prefix 'aoa.cmd'
if (Test-Path $launcher) {
    $state = (& $launcher status --json) -join "`n" | ConvertFrom-Json
    if ($state.running) { & $launcher end } else { & $launcher recover }
    if ($LASTEXITCODE -ne 0) { throw 'Something is not undone yet, so nothing was removed. Run: aoa status' }
    & $launcher quit
    if ($LASTEXITCODE -ne 0) { throw 'AoA would not quit, so nothing was removed.' }
    if (-not $NoShell) { & $launcher autostart off | Out-Null }
    Remove-Item -Recurse -Force (Join-Path $Prefix 'aoa')
    Remove-Item -Force $launcher
    if (-not (Get-ChildItem $Prefix)) { Remove-Item $Prefix }
}
if (-not $NoShell) {
    $path = [Environment]::GetEnvironmentVariable('Path', 'User')
    [Environment]::SetEnvironmentVariable('Path', ((($path -split ';') | Where-Object { $_ -and $_ -ne $Prefix }) -join ';'), 'User')
    $shortcut = Join-Path ([Environment]::GetFolderPath('Programs')) 'AoA.lnk'
    if (Test-Path $shortcut) { Remove-Item $shortcut }
}
if ($Purge) {
    $data = Join-Path $env:LOCALAPPDATA 'AoA'
    if (Test-Path $data) { Remove-Item -Recurse -Force $data }
}
Write-Output 'AoA is removed'
