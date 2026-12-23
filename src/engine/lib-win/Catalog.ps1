#Requires -Version 5.1
<#
.SYNOPSIS
  src/engine/lib-win/Catalog.ps1 —— catalog 数据层加载器（src/engine/lib/catalog.sh 的移植）
.DESCRIPTION
  从 SQLite（由 src/deployments/*.json 生成）读取工具目录到有序映射。
  纯数据，不执行任何安装。
#>

Set-StrictMode -Version 2.0

$script:CAT_ORDER = New-Object System.Collections.Generic.List[string]
$script:CAT_TYPE = [ordered]@{}
$script:CAT_BACKEND = [ordered]@{}
$script:CAT_PACKAGES = [ordered]@{}
$script:CAT_VERSION = [ordered]@{}
$script:CAT_COMMANDS = [ordered]@{}
$script:CAT_TRACK = [ordered]@{}
$script:CAT_DEPS = [ordered]@{}
$script:CAT_DESC = [ordered]@{}
$script:CAT_GROUP = [ordered]@{}
$script:CAT_ACTION = [ordered]@{}
$script:CAT_ARTIFACTS = [ordered]@{}
$script:CAT_SUDO = [ordered]@{}
$script:CAT_PLATFORMS = [ordered]@{}
$script:CAT_WIN_BACKEND = [ordered]@{}
$script:CAT_WIN_PACKAGES = [ordered]@{}
$script:CAT_WIN_COMMANDS = [ordered]@{}
$script:CAT_WIN_VERSION = [ordered]@{}
$script:CAT_WIN_ARTIFACTS = [ordered]@{}
$script:CAT_WIN_DEPS = [ordered]@{}
$script:CAT_WIN_ACTION = [ordered]@{}

$script:DEPLOYMENTS_DIR = ''
$script:DB_FILE = ''

function Get-DeploymentsDir {
  if (-not [string]::IsNullOrEmpty($script:DEPLOYMENTS_DIR)) { return $script:DEPLOYMENTS_DIR }
  $envDir = [Environment]::GetEnvironmentVariable('DEPLOYMENTS_DIR')
  if (-not [string]::IsNullOrEmpty($envDir)) { return $envDir }
  return (Join-Path $script:ProjectDir 'src\deployments')
}

function Get-DbFilePath {
  if (-not [string]::IsNullOrEmpty($script:DB_FILE)) { return $script:DB_FILE }
  $envDb = [Environment]::GetEnvironmentVariable('OS_CONFIG_DB')
  if (-not [string]::IsNullOrEmpty($envDb)) { return $envDb }
  return (Join-Path $script:ProjectDir 'var\db\os-config.db')
}

function Reset-Catalog {
  $script:CAT_ORDER = New-Object System.Collections.Generic.List[string]
  foreach ($name in @('CAT_TYPE','CAT_BACKEND','CAT_PACKAGES','CAT_VERSION','CAT_COMMANDS',
                      'CAT_TRACK','CAT_DEPS','CAT_DESC','CAT_GROUP','CAT_ACTION',
                      'CAT_ARTIFACTS','CAT_SUDO','CAT_PLATFORMS','CAT_WIN_BACKEND',
                      'CAT_WIN_PACKAGES','CAT_WIN_COMMANDS','CAT_WIN_VERSION',
                      'CAT_WIN_ARTIFACTS','CAT_WIN_DEPS','CAT_WIN_ACTION')) {
    Set-Variable -Name $name -Scope Script -Value ([ordered]@{}) -Force
  }
}

function Test-CatalogIdValid {
  param([string]$Id)
  return ($Id -match '^[a-z0-9][a-z0-9_-]*$')
}

function Test-CatalogPkgSpecValid {
  param([string]$Spec)
  if ([string]::IsNullOrEmpty($Spec)) { return $false }
  return ($Spec -match '^[A-Za-z0-9@][A-Za-z0-9._+/@=:~-]*$')
}

function Expand-CatalogVars {
  param([Parameter(Mandatory=$true)][AllowEmptyString()][string]$Raw)
  $out = New-Object System.Text.StringBuilder
  $i = 0
  while ($i -lt $Raw.Length) {
    $c = $Raw[$i]
    if ($c -ne '$') { $null = $out.Append($c); $i++; continue }
    $rest = $Raw.Substring($i + 1)
    if ($rest.StartsWith('{')) {
      $close = $rest.IndexOf('}')
      if ($close -lt 0) { $null = $out.Append($c); $i++; continue }
      $inner = $rest.Substring(1, $close - 1)
      $name = $inner; $def = ''
      $sep = $inner.IndexOf(':-')
      if ($sep -ge 0) {
        $name = $inner.Substring(0, $sep)
        $def = $inner.Substring($sep + 2)
      }
      if ($name -match '^[A-Za-z_][A-Za-z0-9_]*$') {
        $val = [Environment]::GetEnvironmentVariable($name)
        if ([string]::IsNullOrEmpty($val) -and $name -eq 'HOME') { $val = $script:HomeDir }
        if ([string]::IsNullOrEmpty($val)) { $val = $def }
        $null = $out.Append($val)
        $i = $i + 1 + $close + 1
        continue
      }
      $null = $out.Append($c); $i++; continue
    }
    $m = [regex]::Match($rest, '^([A-Za-z_][A-Za-z0-9_]*)')
    if ($m.Success) {
      $name = $m.Groups[1].Value
      $val = [Environment]::GetEnvironmentVariable($name)
      if ([string]::IsNullOrEmpty($val) -and $name -eq 'HOME') { $val = $script:HomeDir }
      if ($null -eq $val) { $val = '' }
      $null = $out.Append($val)
      $i = $i + 1 + $name.Length
      continue
    }
    $null = $out.Append($c); $i++
  }
  return $out.ToString()
}

function Get-PowerShellProfilePath {
  $derived = Join-Path $script:HomeDir 'Documents\WindowsPowerShell\Microsoft.PowerShell_profile.ps1'
  if ($PROFILE -and $PROFILE.StartsWith($script:HomeDir, [System.StringComparison]::OrdinalIgnoreCase)) {
    return $PROFILE
  }
  return $derived
}

function Expand-CatalogArtifacts {
  param([Parameter(Mandatory=$true)][AllowEmptyString()][string]$Raw)
  if ([string]::IsNullOrWhiteSpace($Raw)) { return @() }
  $result = New-Object System.Collections.Generic.List[string]
  foreach ($tok in ($Raw -split '\s+' | Where-Object { $_ -ne '' })) {
    $p = $tok
    if ($p.Contains('${PSPROFILE}')) {
      $p = $p.Replace('${PSPROFILE}', (Get-PowerShellProfilePath))
    }
    $p = Expand-CatalogVars -Raw $p
    if ($p.StartsWith('~')) {
      if ($p.Length -eq 1) { $p = $script:HomeDir }
      elseif ($p[1] -eq '\' -or $p[1] -eq '/') { $p = Join-Path $script:HomeDir $p.Substring(2) }
    }
    if (-not [string]::IsNullOrWhiteSpace($p)) { $result.Add($p) }
  }
  return $result
}

function Register-CatalogAdhoc {
  param(
    [Parameter(Mandatory=$true)][string]$Id,
    [Parameter(Mandatory=$true)][string]$Backend,
    [Parameter(Mandatory=$true)][string]$Packages,
    [string]$Commands = '',
    [string]$Desc = '临时指定'
  )
  if (-not (Test-CatalogIdValid -Id $Id)) {
    Write-ErrorLog ("临时工具 {0} 的标识非法" -f $Id); return 1
  }
  if (-not (Test-CatalogPkgSpecValid -Spec $Packages)) {
    Write-ErrorLog ("临时工具 {0} 的包名非法：{1}（不得含空白或以 - 开头）" -f $Id, $Packages); return 1
  }
  if ((Test-DictHasKey -Dictionary $script:CAT_TYPE -Key $Id)) {
    if ($script:CAT_TYPE[$Id] -eq 'package' -and
        $script:CAT_BACKEND[$Id] -eq $Backend -and
        $script:CAT_PACKAGES[$Id] -eq $Packages) {
      return 0
    }
    Write-ErrorLog ("临时工具 {0} 与已有 catalog 条目冲突" -f $Id)
    return 1
  }

  $script:CAT_ORDER.Add($Id)
  $script:CAT_TYPE[$Id] = 'package'
  $script:CAT_BACKEND[$Id] = $Backend
  $script:CAT_PACKAGES[$Id] = $Packages
  $script:CAT_VERSION[$Id] = ''
  $script:CAT_COMMANDS[$Id] = $Commands
  $script:CAT_TRACK[$Id] = 'latest'
  $script:CAT_DEPS[$Id] = ''
  $script:CAT_DESC[$Id] = $Desc
  $script:CAT_GROUP[$Id] = 'adhoc'
  $script:CAT_ACTION[$Id] = ''
  $script:CAT_ARTIFACTS[$Id] = ''
  $script:CAT_SUDO[$Id] = '0'
  $script:CAT_PLATFORMS[$Id] = 'linux win'
  $script:CAT_WIN_BACKEND[$Id] = $Backend
  $script:CAT_WIN_PACKAGES[$Id] = $Packages
  $script:CAT_WIN_COMMANDS[$Id] = $Commands
  $script:CAT_WIN_VERSION[$Id] = ''
  $script:CAT_WIN_ARTIFACTS[$Id] = ''
  $script:CAT_WIN_DEPS[$Id] = ''
  $script:CAT_WIN_ACTION[$Id] = ''
  return 0
}

function Test-CatalogBackendSupported {
  param([string]$Backend)
  switch ($Backend) {
    'winget'  { return $true }
    'builtin' { return $true }
    'npm'     { return $true }
    default   { return $false }
  }
}

function Assert-CatalogValid {
  $winBackends = @('winget','builtin','npm')
  foreach ($id in $script:CAT_ORDER) {
    $type = $script:CAT_TYPE[$id]
    $plats = $script:CAT_PLATFORMS[$id]
    if ([string]::IsNullOrEmpty($plats)) { $plats = 'linux' }
    $platTokens = @($plats -split '\s+' | Where-Object { $_ -ne '' })
    $onWindows = ($platTokens -contains 'win')
    $effBackend = (Get-CatalogEffective -Id $id -Field 'Backend')

    if ($type -eq 'package') {
      if ($onWindows) {
        if (-not (Test-CatalogBackendSupported -Backend $effBackend)) {
          Write-ErrorLog ("catalog [{0}] 有效 backend 非法：{1}（应为 winget/builtin/npm）" -f $id, $(if ($effBackend) { $effBackend } else { '<空>' }))
          return $false
        }
        if ([string]::IsNullOrEmpty($script:CAT_PACKAGES[$id])) {
          Write-ErrorLog ("catalog [{0}] 缺少 packages" -f $id); return $false
        }
      }
    } elseif ($type -eq 'config') {
      $action = $script:CAT_ACTION[$id]
      if ([string]::IsNullOrEmpty($action)) {
        Write-ErrorLog ("catalog [{0}] 缺少 action" -f $id); return $false
      }
      if ($action -notmatch '^[a-z][a-z0-9_-]*$') {
        Write-ErrorLog ("catalog [{0}] action 非法：{1}（仅允许小写字母、数字、_、-）" -f $id, $action); return $false
      }
    } else {
      Write-ErrorLog ("catalog [{0}] type 非法：{1}（应为 package/config）" -f $id, $type); return $false
    }

    $track = $script:CAT_TRACK[$id]
    if ($track -ne 'latest' -and $track -ne 'pin') {
      Write-ErrorLog ("catalog [{0}] track 非法：{1}（应为 latest/pin）" -f $id, $track); return $false
    }
    if ($track -eq 'pin' -and [string]::IsNullOrEmpty($script:CAT_VERSION[$id])) {
      Write-ErrorLog ("catalog [{0}] track=pin 但缺少 version" -f $id); return $false
    }
    foreach ($dep in ($script:CAT_DEPS[$id] -split '\s+' | Where-Object { $_ -ne '' })) {
      if (-not (Test-DictHasKey -Dictionary $script:CAT_TYPE -Key $dep)) {
        Write-ErrorLog ("catalog [{0}] 依赖未定义的工具：{1}" -f $id, $dep); return $false
      }
    }
    foreach ($dep in ($script:CAT_WIN_DEPS[$id] -split '\s+' | Where-Object { $_ -ne '' })) {
      if (-not (Test-DictHasKey -Dictionary $script:CAT_TYPE -Key $dep)) {
        Write-ErrorLog ("catalog [{0}] win_deps 依赖未定义的工具：{1}" -f $id, $dep); return $false
      }
    }
    foreach ($p in $platTokens) {
      if ($p -ne 'linux' -and $p -ne 'win') {
        Write-ErrorLog ("catalog [{0}] platforms 非法：{1}（应为 linux/win/linux,win）" -f $id, $plats); return $false
      }
    }
    $wb = $script:CAT_WIN_BACKEND[$id]
    if (-not [string]::IsNullOrEmpty($wb) -and ($winBackends -notcontains $wb)) {
      Write-ErrorLog ("catalog [{0}] win_backend 非法：{1}（应为 winget/builtin/npm）" -f $id, $wb); return $false
    }
    $wa = $script:CAT_WIN_ACTION[$id]
    if (-not [string]::IsNullOrEmpty($wa) -and $wa -notmatch '^[a-z][a-z0-9_-]*$') {
      Write-ErrorLog ("catalog [{0}] win_action 非法：{1}（仅允许小写字母、数字、_、-）" -f $id, $wa); return $false
    }
    if ($platTokens -contains 'win' -and $type -eq 'package') {
      if ($effBackend -eq 'winget') {
        if ([string]::IsNullOrEmpty($wb)) {
          Write-ErrorLog ("catalog [{0}] platforms 含 win 且有效 backend={1}，缺少 win_backend" -f $id, $effBackend); return $false
        }
        if ([string]::IsNullOrEmpty($script:CAT_WIN_PACKAGES[$id])) {
          Write-ErrorLog ("catalog [{0}] 声明了 win_backend=winget 但缺少 win_packages" -f $id); return $false
        }
      } elseif ($effBackend -eq 'builtin') {
        if ([string]::IsNullOrEmpty($wb)) {
          Write-ErrorLog ("catalog [{0}] platforms 含 win 且有效 backend={1}，缺少 win_backend=builtin" -f $id, $effBackend); return $false
        }
      }
    }
  }
  return $true
}

function Import-Catalog {
  param([string]$Dir)
  if (-not [string]::IsNullOrEmpty($Dir)) {
    $script:DEPLOYMENTS_DIR = $Dir
    $envDb = [Environment]::GetEnvironmentVariable('OS_CONFIG_DB')
    $defaultDir = Join-Path $script:ProjectDir 'src\deployments'
    if (-not [string]::IsNullOrEmpty($envDb)) {
      $script:DB_FILE = $envDb
    } elseif (-not $Dir.Equals($defaultDir, [System.StringComparison]::OrdinalIgnoreCase)) {
      $script:DB_FILE = (Join-Path $Dir 'os-config.db')
    }
  }
  $sourceDir = Get-DeploymentsDir
  $dbPath = Get-DbFilePath
  Reset-Catalog
  if (-not (Test-Path -LiteralPath $sourceDir -PathType Container)) {
    Write-ErrorLog ("部署目录不存在：{0}" -f $sourceDir); return $false
  }
  $buildPy = Join-Path $script:ProjectDir 'src\db\build.py'
  $queryPy = Join-Path $script:ProjectDir 'src\db\query.py'
  $rc = Invoke-DbPythonStep -Arguments @($buildPy, '--ensure', '--quiet', '--source-dir', $sourceDir, '--db', $dbPath)
  if ($rc -ne 0) {
    # 部署清单损坏时仍允许 --pick/--all 使用 catalog
    $rc = Invoke-DbPythonStep -Arguments @($buildPy, '--quiet', '--catalog-only', '--source-dir', $sourceDir, '--db', $dbPath)
    if ($rc -ne 0) {
      Write-ErrorLog '部署 JSON 加载/数据库生成失败'
      return $false
    }
    Write-WarnLog '部署清单 JSON 校验失败，已仅加载 catalog（--pick/--all 仍可用）'
  }
  $json = Invoke-DbPythonText -Arguments @($queryPy, '--db', $dbPath, '--table', 'tools', '--format', 'json')
  if ($null -eq $json) {
    Write-ErrorLog ("无法读取数据库：{0}" -f $dbPath)
    return $false
  }
  try { $tools = @($json | ConvertFrom-Json) } catch {
    Write-ErrorLog ("数据库工具数据解析失败：{0}" -f $_.Exception.Message)
    return $false
  }
  if ($tools.Count -eq 0) {
    Write-ErrorLog ("数据库中没有工具数据：{0}" -f $dbPath)
    return $false
  }
  foreach ($t in $tools) {
    $id = [string]$t.id
    $script:CAT_ORDER.Add($id)
    $script:CAT_TYPE[$id] = Expand-CatalogVars -Raw ([string]$t.type)
    $script:CAT_BACKEND[$id] = Expand-CatalogVars -Raw ([string]$t.backend)
    $script:CAT_PACKAGES[$id] = Expand-CatalogVars -Raw ([string]$t.packages)
    $script:CAT_VERSION[$id] = Expand-CatalogVars -Raw ([string]$t.version)
    $script:CAT_COMMANDS[$id] = Expand-CatalogVars -Raw ([string]$t.commands)
    $script:CAT_TRACK[$id] = Expand-CatalogVars -Raw ([string]$t.track)
    $script:CAT_DEPS[$id] = Expand-CatalogVars -Raw ([string]$t.deps)
    $script:CAT_DESC[$id] = [string]$t.desc
    $script:CAT_GROUP[$id] = [string]$t.group
    $script:CAT_ACTION[$id] = Expand-CatalogVars -Raw ([string]$t.action)
    $script:CAT_ARTIFACTS[$id] = [string]$t.artifacts
    $script:CAT_SUDO[$id] = [string]$t.sudo
    $script:CAT_PLATFORMS[$id] = Expand-CatalogVars -Raw ([string]$t.platforms)
    $script:CAT_WIN_BACKEND[$id] = Expand-CatalogVars -Raw ([string]$t.win_backend)
    $script:CAT_WIN_PACKAGES[$id] = Expand-CatalogVars -Raw ([string]$t.win_packages)
    $script:CAT_WIN_COMMANDS[$id] = Expand-CatalogVars -Raw ([string]$t.win_commands)
    $script:CAT_WIN_VERSION[$id] = Expand-CatalogVars -Raw ([string]$t.win_version)
    $script:CAT_WIN_ARTIFACTS[$id] = [string]$t.win_artifacts
    $script:CAT_WIN_DEPS[$id] = Expand-CatalogVars -Raw ([string]$t.win_deps)
    $script:CAT_WIN_ACTION[$id] = Expand-CatalogVars -Raw ([string]$t.win_action)
  }
  if (-not (Assert-CatalogValid)) { return $false }
  return $true
}

function Get-CatalogEffective {
  param(
    [Parameter(Mandatory=$true)][string]$Id,
    [Parameter(Mandatory=$true)][ValidateSet('Backend','Packages','Commands','Version','Action','Artifacts')][string]$Field
  )
  $map = @{
    'Backend'   = 'CAT_WIN_BACKEND';   'FallbackBackend'   = 'CAT_BACKEND'
    'Packages'  = 'CAT_WIN_PACKAGES';  'FallbackPackages'  = 'CAT_PACKAGES'
    'Commands'  = 'CAT_WIN_COMMANDS';  'FallbackCommands'  = 'CAT_COMMANDS'
    'Version'   = 'CAT_WIN_VERSION';   'FallbackVersion'   = 'CAT_VERSION'
    'Action'    = 'CAT_WIN_ACTION';    'FallbackAction'    = 'CAT_ACTION'
  }
  if ($Field -eq 'Artifacts') {
    $v = $script:CAT_WIN_ARTIFACTS[$Id]
    if ([string]::IsNullOrWhiteSpace($v)) { $v = $script:CAT_ARTIFACTS[$Id] }
    return $v
  }
  $primary = Get-Variable -Name $map[$Field] -Scope Script -ValueOnly
  $fallback = Get-Variable -Name $map["Fallback$Field"] -Scope Script -ValueOnly
  $v = $primary[$Id]
  if ([string]::IsNullOrEmpty($v)) { $v = $fallback[$Id] }
  return $v
}

function Test-CatalogPlatformOk {
  param([Parameter(Mandatory=$true)][string]$Id)
  $plats = $script:CAT_PLATFORMS[$Id]
  if ([string]::IsNullOrEmpty($plats)) { $plats = 'linux' }
  $tokens = @($plats -split '\s+' | Where-Object { $_ -ne '' })
  if ($tokens -contains 'win') { return $true }
  Write-InfoLog ("[{0}] 不适用于当前平台（platforms={1}），跳过" -f $Id, $plats)
  return $false
}
