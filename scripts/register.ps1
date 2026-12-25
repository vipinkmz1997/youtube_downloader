# Creates the app's shortcuts and lists it under Settings > Apps. Called by Install.bat.
# Per-user only: no administrator rights needed.
#
# The shortcuts start the app with Windows' signed pythonw.exe (no console window) rather than
# a home-made .exe, so Smart App Control lets it run.
param(
    [Parameter(Mandatory = $true)][string]$InstallDir,
    [string]$Python = 'python'  # full path to python.exe (Install.bat passes the one it found)
)
$ErrorActionPreference = 'Stop'

$pythonw = Join-Path (Split-Path (& $Python -c "import sys; print(sys.executable)").Trim()) 'pythonw.exe'
if (-not (Test-Path $pythonw)) { throw "pythonw.exe not found next to python.exe" }
$script = Join-Path $InstallDir 'src\clipcub.py'
$icon = Join-Path $InstallDir 'assets\icon.ico'

$shell = New-Object -ComObject WScript.Shell
$folders = @($InstallDir, [Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))
foreach ($folder in $folders) {
    $link = $shell.CreateShortcut((Join-Path $folder 'Clipcub.lnk'))
    $link.TargetPath = $pythonw
    $link.Arguments = "`"$script`""
    $link.WorkingDirectory = $InstallDir
    $link.IconLocation = "$icon,0"
    $link.Description = 'Save and edit videos and music'
    $link.Save()
}

# The app used to be called "YT Downloader": remove its shortcuts and Settings > Apps entry.
foreach ($folder in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) {
    Remove-Item -LiteralPath (Join-Path $folder 'YT Downloader.lnk') -ErrorAction SilentlyContinue
}
Remove-Item 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\YTDownloader' -Recurse -ErrorAction SilentlyContinue

# Give the shortcuts the app's ID so the taskbar uses the sharp .ico and pinning works.
$links = $folders | ForEach-Object { Join-Path $_ 'Clipcub.lnk' }
& $Python (Join-Path $PSScriptRoot 'set_app_id.py') @links
if ($LASTEXITCODE -ne 0) { throw 'Could not set the app ID on the shortcuts' }

# Version shown in Settings > Apps, read from the app's  __version__ = "x.y.z"  line
$version = (Select-String -Path $script -Pattern '^__version__ = "(.+)"').Matches[0].Groups[1].Value

$key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\Clipcub'
New-Item -Path $key -Force | Out-Null
$values = @{
    DisplayName     = 'Clipcub'
    DisplayIcon     = $icon
    DisplayVersion  = $version
    Publisher       = 'Clipcub'
    InstallLocation = $InstallDir
    UninstallString = "`"$(Join-Path $InstallDir 'Uninstall.bat')`""
}
foreach ($name in $values.Keys) { Set-ItemProperty -Path $key -Name $name -Value $values[$name] }
Set-ItemProperty -Path $key -Name NoModify -Value 1 -Type DWord
Set-ItemProperty -Path $key -Name NoRepair -Value 1 -Type DWord
