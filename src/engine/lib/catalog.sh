#!/usr/bin/env bash
# src/engine/lib/catalog.sh —— catalog 数据层加载器
# SQLite（由 src/deployments/*.json 生成）读入一组关联数组；纯数据，不执行任何安装。
# 不要加 set -e。

declare -gA CAT_TYPE=() CAT_BACKEND=() CAT_PACKAGES=() CAT_VERSION=()
# version 字段展开后的值（与旧实现一致），用于校验失败提示
declare -gA CAT_VERSION_SRC=()
declare -gA CAT_COMMANDS=() CAT_TRACK=() CAT_DEPS=() CAT_DESC=()
declare -gA CAT_GROUP=() CAT_ACTION=() CAT_ARTIFACTS=() CAT_SUDO=()
declare -ga CAT_ORDER=()

# 平台相关字段（Windows 引擎读取；Bash 引擎只解析、不参与逻辑）
declare -gA CAT_PLATFORMS=() CAT_WIN_BACKEND=() CAT_WIN_PACKAGES=()
declare -gA CAT_WIN_COMMANDS=() CAT_WIN_VERSION=() CAT_WIN_ARTIFACTS=()
declare -gA CAT_WIN_DEPS=() CAT_WIN_ACTION=()

DEPLOYMENTS_DIR="${DEPLOYMENTS_DIR:-$PROJECT_DIR/src/deployments}"
DB_FILE="${DB_FILE:-${OS_CONFIG_DB:-$PROJECT_DIR/var/db/os-config.db}}"

catalog_reset() {
  CAT_TYPE=() CAT_BACKEND=() CAT_PACKAGES=() CAT_VERSION=()
  CAT_VERSION_SRC=()
  CAT_COMMANDS=() CAT_TRACK=() CAT_DEPS=() CAT_DESC=()
  CAT_GROUP=() CAT_ACTION=() CAT_ARTIFACTS=() CAT_SUDO=()
  CAT_PLATFORMS=() CAT_WIN_BACKEND=() CAT_WIN_PACKAGES=()
  CAT_WIN_COMMANDS=() CAT_WIN_VERSION=() CAT_WIN_ARTIFACTS=()
  CAT_WIN_DEPS=() CAT_WIN_ACTION=()
  CAT_ORDER=()
}

# catalog_expand_vars <raw> —— 变量替换
#   支持 $VAR、${VAR}、${VAR:-默认值}：变量为空或未定义时使用默认值。
#   只识别 $VAR 形式；文案里的单个 $ 不会被误吞。
catalog_expand_vars() {
  local raw="$1" out="" prefix name def val
  while [[ "$raw" =~ ^([^\$]*)\$\{?([A-Za-z_][A-Za-z0-9_]*)(:-([^}]*))?\}?(.*)$ ]]; do
    prefix="${BASH_REMATCH[1]}"
    name="${BASH_REMATCH[2]}"
    def="${BASH_REMATCH[4]}"
    val="${!name-}"
    if [[ -z "$val" ]]; then val="$def"; fi
    out+="$prefix"
    out+="$val"
    raw="${BASH_REMATCH[5]}"
  done
  out+="$raw"
  printf '%s' "$out"
}

_catalog_valid_id() { [[ "$1" =~ ^[a-z0-9][a-z0-9_-]*$ ]]; }
# 包名会做词拆分后传给 apt/npm/snap：不得含空白，也不得以 - 开头（避免参数注入）。
_catalog_valid_pkg_spec() { [[ "$1" =~ ^[A-Za-z0-9@][A-Za-z0-9._+/@=:~-]*$ ]]; }

_catalog_backend_supported() {
  local b="$1"
  if declare -p BACKEND_SUPPORTED >/dev/null 2>&1; then
    [[ -n "${BACKEND_SUPPORTED[$b]+x}" ]] && return 0
    return 1
  fi
  case "$b" in
    apt|npm|snap|winget|builtin) return 0 ;;
    *) return 1 ;;
  esac
}

# catalog_define_adhoc <id> <backend> <packages> <commands> [desc] —— 临时工具注册
catalog_define_adhoc() {
  local id="$1" backend="$2" packages="$3" commands="$4" desc="${5:-临时指定}"
  _catalog_valid_id "$id" || return 1
  _catalog_valid_pkg_spec "$packages" || {
    log_error "临时工具 $id 的包名非法：$packages（不得含空白或以 - 开头）"
    return 1
  }
  if [[ -n "${CAT_TYPE[$id]+x}" ]]; then
    if [[ "${CAT_TYPE[$id]}" == package \
          && "${CAT_BACKEND[$id]}" == "$backend" \
          && "${CAT_PACKAGES[$id]}" == "$packages" ]]; then
      return 0
    fi
    log_error "临时工具 $id 与已有 catalog 条目冲突（已有：${CAT_TYPE[$id]} ${CAT_BACKEND[$id]:-} ${CAT_PACKAGES[$id]:-}；请求：package $backend $packages）"
    return 1
  fi
  CAT_ORDER+=("$id")
  CAT_TYPE[$id]=package
  CAT_BACKEND[$id]="$backend"
  CAT_PACKAGES[$id]="$packages"
  CAT_VERSION[$id]=""
  CAT_VERSION_SRC[$id]=""
  CAT_COMMANDS[$id]="$commands"
  CAT_TRACK[$id]=latest
  CAT_DEPS[$id]=""
  CAT_DESC[$id]="$desc"
  CAT_GROUP[$id]=adhoc
  CAT_ACTION[$id]=""
  CAT_ARTIFACTS[$id]=""
  CAT_SUDO[$id]=0
  CAT_PLATFORMS[$id]="linux win"
  CAT_WIN_BACKEND[$id]="$backend"
  CAT_WIN_PACKAGES[$id]="$packages"
  CAT_WIN_COMMANDS[$id]="$commands"
  CAT_WIN_VERSION[$id]=""
  CAT_WIN_ARTIFACTS[$id]=""
  CAT_WIN_DEPS[$id]=""
  CAT_WIN_ACTION[$id]=""
}

# catalog_load [deployments-dir] —— 确保 JSON→SQLite 数据库最新，再从数据库加载
catalog_load() {
  local dir="${1:-$DEPLOYMENTS_DIR}"
  catalog_reset
  if [[ -n "${1:-}" ]]; then
    DEPLOYMENTS_DIR="$dir"
    if [[ -n "${OS_CONFIG_DB:-}" ]]; then
      DB_FILE="$OS_CONFIG_DB"
    elif [[ "$dir" != "$PROJECT_DIR/src/deployments" ]]; then
      DB_FILE="$dir/os-config.db"
    fi
  fi
  [[ -d "$DEPLOYMENTS_DIR" ]] || { log_error "部署目录不存在：$DEPLOYMENTS_DIR"; return 1; }
  if ! db_python_run "$PROJECT_DIR/src/db/build.py" --ensure --quiet \
       --source-dir "$DEPLOYMENTS_DIR" --db "$DB_FILE"; then
    # 部署清单损坏时仍允许 --pick/--all 使用 catalog（与旧版 profile 残缺语义一致）
    if db_python_run "$PROJECT_DIR/src/db/build.py" --quiet --catalog-only \
         --source-dir "$DEPLOYMENTS_DIR" --db "$DB_FILE"; then
      log_warn "部署清单 JSON 校验失败，已仅加载 catalog（--pick/--all 仍可用）"
    else
      log_error "部署 JSON 加载/数据库生成失败"
      return 1
    fi
  fi
  local out
  out="$(db_python_run "$PROJECT_DIR/src/db/query.py" --db "$DB_FILE" --table tools --format bash)" || {
    log_error "无法读取数据库：$DB_FILE"
    return 1
  }
  [[ -n "$out" ]] || { log_error "数据库中没有工具数据：$DB_FILE"; return 1; }

  local id type backend packages version commands track deps desc group action artifacts sudo
  local platforms win_backend win_packages win_commands win_version win_artifacts win_deps win_action
  while IFS=$'\x1f' read -r id type backend packages version commands track deps desc group action artifacts sudo platforms win_backend win_packages win_commands win_version win_artifacts win_deps win_action; do
    [[ -n "$id" ]] || continue
    CAT_ORDER+=("$id")
    CAT_TYPE[$id]="$(catalog_expand_vars "$type")"
    CAT_BACKEND[$id]="$(catalog_expand_vars "$backend")"
    CAT_PACKAGES[$id]="$(catalog_expand_vars "$packages")"
    CAT_VERSION[$id]="$(catalog_expand_vars "$version")"
    CAT_VERSION_SRC[$id]="${CAT_VERSION[$id]}"
    CAT_COMMANDS[$id]="$(catalog_expand_vars "$commands")"
    CAT_TRACK[$id]="$(catalog_expand_vars "$track")"
    CAT_DEPS[$id]="$(catalog_expand_vars "$deps")"
    CAT_DESC[$id]="$desc"
    CAT_GROUP[$id]="$group"
    CAT_ACTION[$id]="$(catalog_expand_vars "$action")"
    CAT_ARTIFACTS[$id]="$artifacts"
    CAT_SUDO[$id]="$sudo"
    CAT_PLATFORMS[$id]="$(catalog_expand_vars "$platforms")"
    CAT_WIN_BACKEND[$id]="$(catalog_expand_vars "$win_backend")"
    CAT_WIN_PACKAGES[$id]="$(catalog_expand_vars "$win_packages")"
    CAT_WIN_COMMANDS[$id]="$(catalog_expand_vars "$win_commands")"
    CAT_WIN_VERSION[$id]="$(catalog_expand_vars "$win_version")"
    CAT_WIN_ARTIFACTS[$id]="$win_artifacts"
    CAT_WIN_DEPS[$id]="$(catalog_expand_vars "$win_deps")"
    CAT_WIN_ACTION[$id]="$(catalog_expand_vars "$win_action")"
  done <<<"$out"
  catalog_validate || return 1
}

catalog_validate() {
  local id type backend track dep
  for id in "${CAT_ORDER[@]}"; do
    type="${CAT_TYPE[$id]}"
    case "$type" in
      package)
        backend="${CAT_BACKEND[$id]}"
        _catalog_backend_supported "$backend" || {
          log_error "catalog [$id] backend 非法：${backend:-<空>}（应为 apt/npm/snap/winget/builtin）"
          return 1
        }
        [[ -n "${CAT_PACKAGES[$id]}" ]] || { log_error "catalog [$id] 缺少 packages"; return 1; }
        ;;
      config)
        [[ -n "${CAT_ACTION[$id]}" ]] || { log_error "catalog [$id] 缺少 action"; return 1; }
        [[ "${CAT_ACTION[$id]}" =~ ^[a-z][a-z0-9_-]*$ ]] || {
          log_error "catalog [$id] action 非法：${CAT_ACTION[$id]}（仅允许小写字母、数字、_、-）"
          return 1
        }
        ;;
      *) log_error "catalog [$id] type 非法：${type:-<空>}（应为 package/config）"; return 1 ;;
    esac
    track="${CAT_TRACK[$id]}"
    [[ "$track" == pin || "$track" == latest ]] || { log_error "catalog [$id] track 非法：$track"; return 1; }
    if [[ "$track" == pin && -z "${CAT_VERSION[$id]}" ]]; then
      local src="${CAT_VERSION_SRC[$id]:-}"
      log_error "catalog [$id] track=pin 但缺少 version${src:+（配置项 $src 被设为空值？清空会回落到默认锁定版本）}"
      return 1
    fi
    for dep in ${CAT_DEPS[$id]}; do
      [[ -n "${CAT_TYPE[$dep]+x}" ]] || { log_error "catalog [$id] 依赖未定义的工具：$dep"; return 1; }
    done
  done
}

# catalog_expand_artifacts <id> —— 展开 artifacts 路径（~ 与环境变量）
catalog_expand_artifacts() {
  local id="$1" path
  for path in ${CAT_ARTIFACTS[$id]}; do
    path="$(catalog_expand_vars "$path")"
    printf '%s\n' "${path/#\~/$HOME}"
  done
}
