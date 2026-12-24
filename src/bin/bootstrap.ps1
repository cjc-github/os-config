#Requires -Version 5.1
# bootstrap.ps1 —— 兼容入口：从 JSON 生成 SQLite
$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path))
$env:PYTHONPATH = (Join-Path $root 'src') + $(if ($env:PYTHONPATH) { ';' + $env:PYTHONPATH } else { '' })
$py = $null
$pyArgs = @()
foreach ($cand in @(@{E='python3';A=@()}, @{E='python';A=@()}, @{E='py';A=@('-3')})) {
  if ($null -eq (Get-Command $cand.E -ErrorAction SilentlyContinue)) { continue }
  $checkArgs = @($cand.A) + @('-c', 'import sys')
  & $cand.E @checkArgs 2>$null
  if ($LASTEXITCODE -eq 0) { $py = $cand.E; $pyArgs = @($cand.A); break }
}
if ($null -eq $py) { Write-Error '需要 Python 3'; exit 1 }
$runArgs = @($pyArgs) + @('-m', 'os_config.db.build') + @($args)
& $py @runArgs
exit $LASTEXITCODE
