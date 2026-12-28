# Tao loi tat nZ_CaptionVideo tren Desktop
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$ws = New-Object -ComObject WScript.Shell
$lnk = $ws.CreateShortcut([IO.Path]::Combine([Environment]::GetFolderPath('Desktop'), 'nZ_CaptionVideo.lnk'))
$lnk.TargetPath = Join-Path $root '.venv\Scripts\pythonw.exe'
$lnk.Arguments = '"' + (Join-Path $root 'app.py') + '"'
$lnk.WorkingDirectory = $root
$lnk.Description = 'nZ_CaptionVideo - phu de tu dong'
$lnk.Save()
Write-Host "Da tao loi tat tren Desktop."
