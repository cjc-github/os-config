#Requires -Version 5.1
<#
.SYNOPSIS
  src/engine/lib-win/Export.ps1 —— 把本机状态导出为部署 JSON（src/engine/lib/export.sh 的移植）
.DESCRIPTION
  JSON 是唯一部署清单格式：输出 schema_version/kind/name/desc/extends/tools/params。
  空结果返回 1 且不写文件；写文件用临时文件 + 移动替换。
#>

Set-StrictMode -Version 2.0

$script:ExportParams = @(
  'MIRROR_APT_URL', 'MIRROR_APT_PORTS_URL', 'MIRROR_SKIP_APT', 'MIRROR_SKIP_APT_UPDATE',
  'APT_UPGRADE', 'PROXY_ENABLED', 'PROXY_HOST', 'PROXY_PORT', 'PROXY_TEST_URL',
  'PROXY_CONNECT_TIMEOUT', 'PROXY_MAX_TIME', 'NO_PROXY', 'GIT_USER_NAME', 'GIT_USER_EMAIL',
  'SSH_KEY_TYPE', 'JOURNALD_MAX_USE', 'NODE_VERSION', 'NODE_LTS_MAJOR', 'NVM_VERSION', 'NPM_REGISTRY'
)

function Export-ProfileRun {
  param([string]$OutputPath)

  if ([string]::IsNullOrEmpty($OutputPath)) {
    $OutputPath = (Join-Path $script:ProjectDir 'src\deployments\exported.json')
  }

  $installed = New-Object System.Collections.Generic.List[string]
  $configCount = 0
  foreach ($id in $script:CAT_ORDER) {
    if ($script:CAT_TYPE[$id] -eq 'config') {
      if (Test-StateHas -Tool $id) { $installed.Add($id); $configCount++ }
    } else {
      if (Test-EngineToolInstalled -Id $id) { $installed.Add($id) }
    }
  }

  if ($installed.Count -eq 0) {
    Write-WarnLog '未发现已安装的工具或已应用的配置，未生成部署清单'
    Write-WarnLog '先执行一次 install，或用 --pick 指定要导出的选择'
    return 1
  }

  $pkgCount = $installed.Count - $configCount
  Write-InfoLog ("已安装的 catalog 条目：{0} 个包 + {1} 个配置动作" -f $pkgCount, $configCount)

  $ordered = New-Object System.Collections.Generic.List[string]
  $picked = @{}
  foreach ($i in $installed) { $picked[$i] = $true }
  foreach ($id in $script:CAT_ORDER) { if ((Test-DictHasKey -Dictionary $picked -Key $id)) { $ordered.Add($id) } }

  $fileName = Split-Path -Leaf $OutputPath
  $profileName = $fileName
  if ($profileName.EndsWith('.json')) { $profileName = $profileName.Substring(0, $profileName.Length - 5) }
  elseif ($profileName.EndsWith('.conf')) { $profileName = $profileName.Substring(0, $profileName.Length - 5) }

  $paramParts = New-Object System.Collections.Generic.List[string]
  foreach ($key in $script:ExportParams) {
    $val = [Environment]::GetEnvironmentVariable($key)
    if ([string]::IsNullOrEmpty($val)) { continue }
    $paramParts.Add(('"{0}":"{1}"' -f (ConvertTo-JsonLiteral -Text $key), (ConvertTo-JsonLiteral -Text $val)))
  }

  $sb = New-Object System.Text.StringBuilder
  $null = $sb.AppendLine('{')
  $null = $sb.AppendLine('  "schema_version": 1,')
  $null = $sb.AppendLine('  "kind": "deployment",')
  $null = $sb.AppendLine(('  "name": "{0}",' -f (ConvertTo-JsonLiteral -Text $profileName)))
  $null = $sb.AppendLine(('  "desc": "由 export 生成（{0} 项）",' -f $ordered.Count))
  $null = $sb.AppendLine('  "extends": "",')
  $null = $sb.AppendLine(('  "tools": {0},' -f (ConvertTo-JsonStringArray -Values @($ordered))))
  $null = $sb.AppendLine(('  "params": {{{0}}}' -f ($paramParts -join ',')))
  $null = $sb.AppendLine('}')

  $dir = Split-Path -Parent $OutputPath
  if (-not [string]::IsNullOrEmpty($dir) -and -not (Test-Path -LiteralPath $dir)) {
    try { $null = New-Item -ItemType Directory -Path $dir -Force -ErrorAction Stop } catch { }
  }
  $tmp = [System.IO.Path]::GetTempFileName()
  try {
    [System.IO.File]::WriteAllText($tmp, $sb.ToString(), (New-Object System.Text.UTF8Encoding $false))
    Move-Item -LiteralPath $tmp -Destination $OutputPath -Force -ErrorAction Stop
  } catch {
    try { Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue } catch { }
    Write-ErrorLog ("无法写入导出的部署清单：{0}（{1}）" -f $OutputPath, $_.Exception.Message)
    return 1
  }

  Write-OkLog ("已导出 {0} 项 → {1}" -f $ordered.Count, $OutputPath)
  Write-InfoLog 'cp src/config/user.env.example src/config/user.env（按导出参数核对）'
  Write-InfoLog (".\src\bin\setup.ps1 install --profile {0}" -f $profileName)
  Write-Host ''
  Write-Host ("导出的 profile（{0} 项）：" -f $ordered.Count)
  foreach ($id in $ordered) {
    Write-Host ("  {0,-14} {1}" -f $id, $script:CAT_DESC[$id])
  }
  return 0
}
