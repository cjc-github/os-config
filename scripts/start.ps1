# os-config 一键启动（Windows PowerShell）：转发到跨平台 scripts/start.py。
# 用法: ./scripts/start.ps1 [-mode prod] [-backend-port 8765] [-frontend-port 5173] [-no-open]
$ErrorActionPreference = "Stop"

$ProjectDir = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectDir

$Py = $null
$PyArgs = @()
foreach ($cand in @(@{E='python';A=@()}, @{E='python3';A=@()}, @{E='py';A=@('-3')})) {
    if ($null -eq (Get-Command $cand.E -ErrorAction SilentlyContinue)) { continue }
    $checkArgs = @($cand.A) + @('-c', 'import sys')
    & $cand.E @checkArgs 2>$null
    if ($LASTEXITCODE -eq 0) { $Py = $cand.E; $PyArgs = $cand.A; break }
}
if ($null -eq $Py) {
    Write-Host "错误: 未找到 Python 3.10+。" -ForegroundColor Red
    exit 1
}

$runArgs = @($PyArgs) + @((Join-Path $ProjectDir 'scripts\start.py')) + $args
& $Py @runArgs
exit $LASTEXITCODE
