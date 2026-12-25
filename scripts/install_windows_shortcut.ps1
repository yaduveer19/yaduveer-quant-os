# Installs YADUVEER QUANT OS shortcuts on the Desktop and Start Menu (user-level, no admin).
# Phase 23: shortcuts target pythonw.exe directly (zero console) and open the native app window.
$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$Launcher = Join-Path $RepoRoot "desktop\launcher.py"
$Icon = Join-Path $RepoRoot "desktop\assets\yaduveer_logo.ico"

if (-not (Test-Path $Launcher)) { throw "Launcher not found: $Launcher" }
if (-not (Test-Path $Icon)) { throw "Icon not found: $Icon. Run scripts\generate_app_logo.py first." }

# Find pythonw.exe (no console window). Fall back to python.exe only if missing.
$PythonW = $null
foreach ($Candidate in @(
    (Join-Path $RepoRoot ".venv\Scripts\pythonw.exe"),
    (Join-Path $RepoRoot "python\.venv\Scripts\pythonw.exe")
)) {
    if (Test-Path $Candidate) { $PythonW = $Candidate; break }
}
if (-not $PythonW) {
    $Cmd = Get-Command pythonw.exe -ErrorAction SilentlyContinue
    if ($Cmd) { $PythonW = $Cmd.Source }
}
if (-not $PythonW) {
    $Cmd = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($Cmd) { $PythonW = $Cmd.Source }
}
if (-not $PythonW) { throw "pythonw.exe / python.exe not found on PATH." }

$Arguments = "`"$Launcher`" --autopilot"

$Desktop = [Environment]::GetFolderPath("Desktop")
$Programs = [Environment]::GetFolderPath("Programs")

$Shell = New-Object -ComObject WScript.Shell

foreach ($Dir in @($Desktop, $Programs)) {
    $ShortcutPath = Join-Path $Dir "YADUVEER QUANT OS.lnk"
    $Shortcut = $Shell.CreateShortcut($ShortcutPath)
    $Shortcut.TargetPath = $PythonW
    $Shortcut.Arguments = $Arguments
    $Shortcut.WorkingDirectory = $RepoRoot
    $Shortcut.IconLocation = $Icon
    $Shortcut.Description = "YADUVEER QUANT OS - Native Desktop App"
    $Shortcut.WindowStyle = 1
    $Shortcut.Save()
    if ((Test-Path $ShortcutPath) -and ((Get-Item $ShortcutPath).Length -gt 0)) {
        Write-Output "Created: $ShortcutPath"
        Write-Output "  TargetPath : $($Shortcut.TargetPath)"
        Write-Output "  Arguments  : $($Shortcut.Arguments)"
        Write-Output "  Icon       : $($Shortcut.IconLocation)"
    } else {
        throw "Failed to create shortcut: $ShortcutPath"
    }
}

Write-Output "Done."
