# Removes AoA. Stops first if a session's changes cannot be undone. Asks for
# administrator rights only if AoA was installed with them.
param(
    [string]$Prefix,        # Default: the folder this script was installed to.
    [string]$StartMenu = [Environment]::GetFolderPath('Programs'),
    [switch]$Purge,         # Also remove settings, history and logs.
    [switch]$Pause,         # Wait for Enter at the end, for the Start menu entry.
    [switch]$FilesOnly      # Internal: the administrator step.
)
$ErrorActionPreference = 'Stop'
if (-not $Prefix) {
    $Prefix = if (Test-Path (Join-Path $PSScriptRoot 'aoa.cmd')) { $PSScriptRoot } else { Join-Path $env:LOCALAPPDATA 'Programs\AoA' }
}

function Remove-App {
    foreach ($name in 'aoa', 'aoa.new', 'aoa.cmd', 'uninstall.ps1') {
        $path = Join-Path $Prefix $name
        if (Test-Path $path) { Remove-Item -Recurse -Force $path }
    }
    if ((Test-Path $Prefix) -and -not (Get-ChildItem -Force $Prefix)) { Remove-Item $Prefix }
}

if ($FilesOnly) { Remove-App; exit 0 }
try {
    $launcher = Join-Path $Prefix 'aoa.cmd'
    if (Test-Path $launcher) {
        $state = (& $launcher status --json) -join "`n" | ConvertFrom-Json
        if ($state.running) { & $launcher end } else { & $launcher recover }
        if ($LASTEXITCODE -ne 0) { throw 'something is not undone yet, so nothing was removed. Run: aoa status' }
        & $launcher quit
        if ($LASTEXITCODE -ne 0) { throw 'AoA would not quit, so nothing was removed.' }
        & $launcher autostart off | Out-Null
        try { Remove-App } catch {
            Write-Output 'Removing the files needs administrator rights...'
            Start-Process powershell.exe "-NoProfile -ExecutionPolicy Bypass -File `"$(Join-Path $Prefix 'uninstall.ps1')`" -Prefix `"$Prefix`" -FilesOnly" -Verb RunAs -Wait
            if (Test-Path $launcher) { throw 'the files could not be removed.' }
        }
        foreach ($name in 'AoA.lnk', 'Uninstall AoA.lnk') {
            $path = Join-Path $StartMenu $name
            if (Test-Path $path) { Remove-Item -Force $path }
        }
    }

    $key = [Microsoft.Win32.Registry]::CurrentUser.CreateSubKey('Environment')
    try {
        $path = [string]$key.GetValue('Path', '', 'DoNotExpandEnvironmentNames')
        if (($path -split ';') -contains $Prefix) {
            $key.SetValue('Path', ((($path -split ';') | Where-Object { $_ -ne $Prefix }) -join ';'), $key.GetValueKind('Path'))
            [Environment]::SetEnvironmentVariable('AOA_PATH_CHANGED', $null, 'User')
        }
    } finally { $key.Close() }

    if ($Purge) {
        $data = Join-Path $env:LOCALAPPDATA 'AoA'
        if (Test-Path $data) { Remove-Item -Recurse -Force $data }
    }
    Write-Output 'AoA is removed'
    $code = 0
} catch {
    Write-Output "Not removed: $_"
    $code = 1
}
if ($Pause) { Read-Host 'Press Enter to close' | Out-Null }
exit $code
