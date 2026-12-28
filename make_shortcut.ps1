<#
.SYNOPSIS
    Tao loi tat nZ Media tren man hinh Desktop (chay an console qua nZ_Media.vbs).
#>
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$vbs = Join-Path $root "nZ_Media.vbs"
if (-not (Test-Path -LiteralPath $vbs)) {
    throw "Khong thay $vbs"
}
$desktop = [Environment]::GetFolderPath("Desktop")
$lnkPath = Join-Path $desktop "nZ Media.lnk"
$ws = New-Object -ComObject WScript.Shell
$sc = $ws.CreateShortcut($lnkPath)
$sc.TargetPath = "$env:SystemRoot\System32\wscript.exe"
$sc.Arguments = "`"$vbs`""
$sc.WorkingDirectory = $root
$sc.Description = "nZ Media — Trung tam He sinh thai Media & AI khong-CUDA"
$ico = Join-Path $root "apps\nZ_CaptionVideo\assets\logo_256.png"
if (Test-Path -LiteralPath $ico) {
    # Windows shortcut chi dung .ico; neu co .ico thi gan
    $icoFile = Join-Path $root "apps\nZ_CaptionVideo\assets\logo.ico"
    if (Test-Path -LiteralPath $icoFile) { $sc.IconLocation = $icoFile }
}
$sc.Save()
Write-Host "Da tao loi tat: $lnkPath"
