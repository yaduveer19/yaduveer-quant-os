# Installs YADUVEER QUANT OS shortcuts on the Desktop and Start Menu (user-level, no admin).
$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$Target = Join-Path $RepoRoot "LAUNCH_YADUVEER_OS.bat"
$Icon = Join-Path $RepoRoot "desktop\assets\yaduveer_logo.ico"

if (-not (Test-Path $Target)) { throw "Launcher not found: $Target" }
if (-not (Test-Path $Icon)) { throw "Icon not found: $Icon. Run scripts\generate_app_logo.py first." }

$Desktop = [Environment]::GetFolderPath("Desktop")
$Programs = [Environment]::GetFolderPath("Programs")

$Shell = New-Object -ComObject WScript.Shell

foreach ($Dir in @($Desktop, $Programs)) {
    $ShortcutPath = Join-Path $Dir "YADUVEER QUANT OS.lnk"
    $Shortcut = $Shell.CreateShortcut($ShortcutPath)
    $Shortcut.TargetPath = $Target
    $Shortcut.WorkingDirectory = $RepoRoot
    $Shortcut.IconLocation = $Icon
    $Shortcut.Description = "YADUVEER QUANT OS - Quant Trading Desktop"
    $Shortcut.WindowStyle = 1
    $Shortcut.Save()
    if ((Test-Path $ShortcutPath) -and ((Get-Item $ShortcutPath).Length -gt 0)) {
        Write-Output "Created: $ShortcutPath"
    } else {
        throw "Failed to create shortcut: $ShortcutPath"
    }
}

Write-Output "Done."
