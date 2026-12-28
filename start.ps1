# 根目录快捷入口：转发到 scripts\start.ps1。
& (Join-Path $PSScriptRoot "scripts\start.ps1") @args
exit $LASTEXITCODE
