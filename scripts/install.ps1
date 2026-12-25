# Installs AoA for the current user. No administrator rights, no pip, no downloads.
param(
    [string]$Prefix = (Join-Path $env:LOCALAPPDATA 'Programs\AoA'),
    [switch]$NoShell  # Leave PATH and the Start menu alone.
)
$ErrorActionPreference = 'Stop'

$source = Join-Path (Split-Path $PSScriptRoot -Parent) 'src\aoa'
$python = $null
foreach ($candidate in @('py', 'python', 'python3')) {
    if (-not (Get-Command $candidate -ErrorAction SilentlyContinue)) { continue }
    $code = 'import sys; print(sys.executable if sys.version_info >= (3, 10) else str())'
    $found = & $candidate -c $code
    if ($LASTEXITCODE -eq 0 -and $found) { $python = "$found".Trim(); break }
}
if (-not $python) { throw 'Python 3.10 or later is needed: https://www.python.org/downloads/windows/' }

$launcher = Join-Path $Prefix 'aoa.cmd'
if (Test-Path $launcher) {
    $state = (& $launcher status --json) -join "`n" | ConvertFrom-Json
    if ($state.app) {
        & $launcher quit
        if ($LASTEXITCODE -ne 0) { throw 'The running AoA would not quit; see the message above.' }
    }
}

New-Item -ItemType Directory -Force $Prefix | Out-Null
$app = Join-Path $Prefix 'aoa'
if (Test-Path $app) { Remove-Item -Recurse -Force $app }
Copy-Item -Recurse $source $app
[IO.File]::WriteAllText($launcher, "@`"$python`" `"%~dp0aoa`" %*`r`n", [Text.Encoding]::Default)

if (-not $NoShell) {
    $path = [Environment]::GetEnvironmentVariable('Path', 'User')
    if (($path -split ';') -notcontains $Prefix) {
        [Environment]::SetEnvironmentVariable('Path', ("$path".TrimEnd(';') + ";$Prefix").TrimStart(';'), 'User')
    }
    $windowless = Join-Path (Split-Path $python) 'pythonw.exe'
    $shortcut = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path ([Environment]::GetFolderPath('Programs')) 'AoA.lnk'))
    $shortcut.TargetPath = $windowless
    $shortcut.Arguments = "`"$app`" panel"
    $shortcut.Description = 'Timed keep-awake sessions'
    $shortcut.Save()
}
Write-Output "Installed $(& $launcher --version) to $Prefix"
Write-Output 'Next: open a new terminal and run aoa doctor'
