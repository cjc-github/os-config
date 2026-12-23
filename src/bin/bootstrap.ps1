#Requires -Version 5.1
<#
.SYNOPSIS
  bootstrap.ps1 —— 从 src\deployments\*.json 校验并生成 var\db\os-config.db
.DESCRIPTION
  git clone 后执行一次；setup.ps1/ui.ps1 也会自动检测并重建过期数据库。
#>
Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Continue'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

$script:ProjectDir = Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path))

$pyExe = $null
$pyArgs = @()
foreach ($cand in @(
  @{ Exe = 'python3'; Args = @() },
  @{ Exe = 'python';  Args = @() },
  @{ Exe = 'py';      Args = @('-3') }
)) {
  if ($null -eq (Get-Command $cand.Exe -ErrorAction SilentlyContinue)) { continue }
  try {
    $null = & $cand.Exe @($cand.Args) -c 'import sqlite3' 2>$null
    if ($LASTEXITCODE -eq 0) { $pyExe = $cand.Exe; $pyArgs = @($cand.Args); break }
  } catch { }
}
if ($null -eq $pyExe) {
  Write-Error '需要 Python 3（含 sqlite3）来生成部署数据库'
  exit 1
}

$buildPy = Join-Path $script:ProjectDir 'src\db\build.py'
$sourceDir = Join-Path $script:ProjectDir 'src\deployments'
$dbPath = Join-Path $script:ProjectDir 'var\db\os-config.db'
& $pyExe @pyArgs $buildPy --source-dir $sourceDir --db $dbPath @args
exit $LASTEXITCODE
