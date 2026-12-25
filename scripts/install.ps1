# Installs AoA with everything it needs, and opens it. Works in a normal or an
# administrator window: each step runs without administrator rights first, and
# asks for them only if that fails. Run it from a checkout, or on its own:
#   irm https://raw.githubusercontent.com/Kanha02052002/AOA/main/scripts/install.ps1 | iex
param(
    [string]$Prefix = (Join-Path $env:LOCALAPPDATA 'Programs\AoA'),
    [string]$StartMenu = [Environment]::GetFolderPath('Programs'),
    [switch]$NoPath,        # Do not add the aoa command to PATH.
    [switch]$NoLaunch,      # Do not open AoA afterwards.
    [string]$FilesOnlyFor   # Internal: the administrator step, which only copies files.
)

& {  # A scope of its own, so that nothing is left behind in your window.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'  # The progress bar slows downloads down a lot.
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
$archive = 'https://github.com/Kanha02052002/AOA/archive/refs/heads/main.zip'
$pythonVersion = '3.13.17'
$temporary = Join-Path ([IO.Path]::GetTempPath()) ('aoa-' + [Guid]::NewGuid())
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)

function Find-Python {
    # The window needs Tk, which a Python install can leave out.
    $code = 'import sys, importlib.util as u; print(sys.executable if sys.version_info >= (3, 10) and u.find_spec(''_tkinter'') else str())'
    $candidates = @('py', 'python', 'python3' | Where-Object { Get-Command $_ -ErrorAction SilentlyContinue })
    # A Python installed a moment ago is not on this window's PATH yet.
    foreach ($folder in "$env:LOCALAPPDATA\Programs\Python\Python3*", "$env:ProgramFiles\Python3*") {
        $candidates += @(Get-Item "$folder\python.exe" -ErrorAction SilentlyContinue | ForEach-Object FullName)
    }
    foreach ($candidate in $candidates) {
        $found = & $candidate -c $code
        if ($LASTEXITCODE -eq 0 -and $found) { return "$found".Trim() }
    }
}

function Install-Python {
    $kind = if ($env:PROCESSOR_ARCHITECTURE -eq 'ARM64') { 'arm64' } else { 'amd64' }
    $setup = Join-Path $temporary 'python.exe'
    Write-Host "Downloading Python $pythonVersion from python.org..."
    Invoke-WebRequest -UseBasicParsing "https://www.python.org/ftp/python/$pythonVersion/python-$pythonVersion-$kind.exe" -OutFile $setup
    $signature = Get-AuthenticodeSignature $setup
    if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch '^CN=Python Software Foundation,') {
        throw 'The Python download is not signed by the Python Software Foundation, so it was not run.'
    }
    Write-Host 'Installing Python for your account...'
    $run = Start-Process $setup '/quiet InstallAllUsers=0 Include_launcher=0 Include_test=0' -Wait -PassThru
    $python = Find-Python
    if ($python) { return $python }
    Write-Host "That did not work (code $($run.ExitCode)). Trying as administrator, for all users..."
    $run = Start-Process $setup '/quiet InstallAllUsers=1 Include_launcher=0 Include_test=0' -Verb RunAs -Wait -PassThru
    $python = Find-Python
    if ($python) { return $python }
    throw "Python could not be installed (code $($run.ExitCode)). Install it from https://www.python.org/downloads/windows/ and run this again."
}

function Copy-App([string]$Root, [string]$Folder, [string]$Python) {
    New-Item -ItemType Directory -Force $Folder | Out-Null
    $new = Join-Path $Folder 'aoa.new'
    if (Test-Path $new) { Remove-Item -Recurse -Force $new }
    Copy-Item -Recurse (Join-Path $Root 'src\aoa') $new
    $app = Join-Path $Folder 'aoa'
    if (Test-Path $app) { Remove-Item -Recurse -Force $app }
    Move-Item $new $app
    Copy-Item -Force (Join-Path $Root 'scripts\uninstall.ps1') $Folder
    [IO.File]::WriteAllText((Join-Path $Folder 'aoa.cmd'), "@`"$Python`" `"%~dp0aoa`" %*`r`n", [Text.Encoding]::Default)
}

function Add-ToPath([string]$Folder) {
    # Through the registry, so entries such as %USERPROFILE%\bin stay as written.
    $key = [Microsoft.Win32.Registry]::CurrentUser.CreateSubKey('Environment')
    try {
        $path = [string]$key.GetValue('Path', '', 'DoNotExpandEnvironmentNames')
        if (($path -split ';') -contains $Folder) { return }
        $key.SetValue('Path', ($path.TrimEnd(';') + ";$Folder").TrimStart(';'), 'ExpandString')
    } finally { $key.Close() }
    # Setting any variable this way tells open programs that PATH changed.
    [Environment]::SetEnvironmentVariable('AOA_PATH_CHANGED', $null, 'User')
}

function Add-Shortcut([string]$Name, [string]$Target, [string]$Arguments, [string]$Description) {
    $shortcut = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $StartMenu "$Name.lnk"))
    $shortcut.TargetPath = $Target
    $shortcut.Arguments = $Arguments
    $shortcut.Description = $Description
    $shortcut.IconLocation = Join-Path $Prefix 'aoa\assets\aoa.ico'
    $shortcut.Save()
}

if ($FilesOnlyFor) {
    Copy-App (Split-Path $PSScriptRoot -Parent) $Prefix $FilesOnlyFor
    return
}

New-Item -ItemType Directory $temporary | Out-Null
try {
    $python = Find-Python
    if (-not $python) { $python = Install-Python }

    if ($PSScriptRoot -and (Test-Path (Join-Path $PSScriptRoot '..\src\aoa\__main__.py'))) {
        $root = Split-Path $PSScriptRoot -Parent
    } else {
        Write-Host 'Downloading AoA...'
        Invoke-WebRequest -UseBasicParsing $archive -OutFile (Join-Path $temporary 'aoa.zip')
        Expand-Archive (Join-Path $temporary 'aoa.zip') (Join-Path $temporary 'aoa')
        $root = (Get-ChildItem (Join-Path $temporary 'aoa') -Directory | Select-Object -First 1).FullName
        if (-not (Test-Path (Join-Path $root 'src\aoa\__main__.py'))) { throw 'The download does not contain AoA.' }
    }

    $shared = Join-Path $env:ProgramFiles 'AoA'
    foreach ($launcher in (Join-Path $Prefix 'aoa.cmd'), (Join-Path $shared 'aoa.cmd')) {
        if (-not (Test-Path $launcher)) { continue }
        $state = (& $launcher status --json) -join "`n" | ConvertFrom-Json
        if ($state.running) { throw 'An AoA session is running. End it, then run this again.' }
        if ($state.app) {
            & $launcher quit | Out-Null
            if ($LASTEXITCODE -ne 0) { throw 'The running AoA would not quit. Quit it from the tray, then run this again.' }
        }
    }

    try {
        Copy-App $root $Prefix $python
        & (Join-Path $Prefix 'aoa.cmd') --version | Out-Null
        if ($LASTEXITCODE -ne 0) { throw 'the installed copy does not run' }
    } catch {
        if ($isAdmin) { throw }
        Write-Host "Installing to $Prefix did not work: $_"
        Write-Host "Trying as administrator, to $shared..."
        $Prefix = $shared
        $script = Join-Path $root 'scripts\install.ps1'
        Start-Process powershell.exe "-NoProfile -ExecutionPolicy Bypass -File `"$script`" -Prefix `"$Prefix`" -FilesOnlyFor `"$python`"" -Verb RunAs -Wait
        if (-not (Test-Path (Join-Path $Prefix 'aoa.cmd'))) { throw 'AoA could not be installed as administrator either.' }
    }
} finally {
    Remove-Item -Recurse -Force $temporary
}

$app = Join-Path $Prefix 'aoa'
$windowless = Join-Path (Split-Path $python) 'pythonw.exe'
New-Item -ItemType Directory -Force $StartMenu | Out-Null
Add-Shortcut 'AoA' $windowless "`"$app`" panel" 'Keep this computer awake for a set time'
Add-Shortcut 'Uninstall AoA' (Join-Path $PSHOME 'powershell.exe') "-NoProfile -ExecutionPolicy Bypass -File `"$Prefix\uninstall.ps1`" -StartMenu `"$StartMenu`" -Pause" 'Remove AoA'
if (-not $NoPath) { Add-ToPath $Prefix }

Write-Host "Installed $(& (Join-Path $Prefix 'aoa.cmd') --version) to $Prefix"
Write-Host 'Open AoA from the Start menu at any time.'
if (-not $NoLaunch) {
    # Through Explorer, so AoA itself never runs with administrator rights.
    Start-Process explorer.exe "`"$(Join-Path $StartMenu 'AoA.lnk')`""
}
}
