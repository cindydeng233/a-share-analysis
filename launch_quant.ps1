$ErrorActionPreference = 'Stop'
$quantDir = $PSScriptRoot
$quantVenvPython = Join-Path $quantDir '.venv\Scripts\python.exe'
$quantPython = if (Test-Path -LiteralPath $quantVenvPython) { $quantVenvPython } else { (Get-Command python -ErrorAction Stop).Source }
$env:QUANT_PORT = '8877'
$env:PYTHONIOENCODING = 'utf-8'
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
New-Item -ItemType Directory -Path (Join-Path $quantDir 'logs') -Force | Out-Null
$listener = Get-NetTCPConnection -LocalPort 8877 -State Listen -ErrorAction SilentlyContinue
if ($listener) {
    Write-Output '8877 is already in use. Existing service left running.'
    exit 0
}
$proc = Start-Process -FilePath $quantPython -ArgumentList '-u app.py' -WorkingDirectory $quantDir -WindowStyle Hidden -RedirectStandardOutput (Join-Path $quantDir "logs\quant-$stamp.out.log") -RedirectStandardError (Join-Path $quantDir "logs\quant-$stamp.err.log") -PassThru
Write-Output "Quant service PID: $($proc.Id); URL: http://127.0.0.1:8877/"
