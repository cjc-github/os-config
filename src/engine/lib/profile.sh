#!/usr/bin/env bash
# src/engine/lib/profile.sh —— 部署清单（JSON→SQLite）加载、extends 继承与工具名解析
# 不要加 set -e。

declare -gA PROF_DESC=() PROF_EXTENDS=() PROF_TOOLS=()
declare -ga PROF_ORDER=()

DEPLOYMENTS_DIR="${DEPLOYMENTS_DIR:-$PROJECT_DIR/src/deployments}"
DB_FILE="${DB_FILE:-${OS_CONFIG_DB:-$PROJECT_DIR/var/db/os-config.db}}"

profile_reset() {
  PROF_DESC=() PROF_EXTENDS=() PROF_TOOLS=()
  PROF_ORDER=()
}

# profile_load_file <deployment.json> —— 解析单份 JSON 部署清单（export 产物）
profile_load_file() {
  local file="$1" out name desc extends tools
  [[ -f "$file" ]] || { log_error "profile 文件不存在：$file"; return 1; }
  out="$(db_python_run "$PROJECT_DIR/src/db/query.py" --profile-file "$file" --format bash)" || {
    log_error "profile JSON 无法解析：$file"
    return 1
  }
  while IFS=$'\x1f' read -r name desc extends tools; do
    [[ -n "$name" ]] || continue
    if [[ -n "${PROF_DESC[$name]+x}" ]]; then
      log_error "profile 重名：$name（$file）"
      return 1
    fi
    PROF_ORDER+=("$name")
    PROF_DESC[$name]="$desc"
    PROF_EXTENDS[$name]="$extends"
    PROF_TOOLS[$name]="$tools"
  done <<<"$out"
  return 0
}

# profile_load [deployments-dir|deployment.json]
profile_load() {
  local target="${1:-}"
  profile_reset
  if [[ -n "$target" && -f "$target" ]]; then
    profile_load_file "$target" || return 1
    return 0
  fi
  if [[ -n "$target" ]]; then
    DEPLOYMENTS_DIR="$target"
    if [[ -n "${OS_CONFIG_DB:-}" ]]; then
      DB_FILE="$OS_CONFIG_DB"
    elif [[ "$target" != "$PROJECT_DIR/src/deployments" ]]; then
      DB_FILE="$target/os-config.db"
    fi
  fi
  [[ -d "$DEPLOYMENTS_DIR" ]] || { log_error "profile 路径不存在：$DEPLOYMENTS_DIR"; return 1; }
  if ! db_python_run "$PROJECT_DIR/src/db/build.py" --ensure --quiet \
       --source-dir "$DEPLOYMENTS_DIR" --db "$DB_FILE"; then
    log_error "部署 JSON 加载/数据库生成失败"
    return 1
  fi
  local out
  out="$(db_python_run "$PROJECT_DIR/src/db/query.py" --db "$DB_FILE" --table deployments --format bash)" || {
    log_error "无法读取数据库：$DB_FILE"
    return 1
  }
  local name desc extends tools
  while IFS=$'\x1f' read -r name desc extends tools; do
    [[ -n "$name" ]] || continue
    PROF_ORDER+=("$name")
    PROF_DESC[$name]="$desc"
    PROF_EXTENDS[$name]="$extends"
    PROF_TOOLS[$name]="$tools"
  done <<<"$out"
  (( ${#PROF_ORDER[@]} > 0 )) || { log_error "部署目录为空：$DEPLOYMENTS_DIR"; return 1; }
  return 0
}

# profile_tokens <name> —— 输出该 profile 合并后的工具 token（父在前，子在后；去重保序）
profile_tokens() {
  local name="$1"
  [[ -n "${PROF_DESC[$name]+x}" ]] || { log_error "未知 profile：$name"; return 1; }

  local -a chain=()
  local cur="$name" guard=0
  while [[ -n "$cur" ]]; do
    [[ -n "${PROF_DESC[$cur]+x}" ]] || { log_error "profile $name 的 extends 指向未知 profile：$cur"; return 1; }
    chain=("$cur" "${chain[@]}")
    cur="${PROF_EXTENDS[$cur]}"
    guard=$((guard + 1))
    (( guard > 32 )) && { log_error "profile $name 的 extends 存在循环"; return 1; }
  done

  local -A seen=()
  local p token
  for p in "${chain[@]}"; do
    local -a toks=()
    IFS=',' read -r -a toks <<<"${PROF_TOOLS[$p]}"
    for token in "${toks[@]}"; do
      token="$(util_trim "$token")"
      [[ -n "$token" ]] || continue
      [[ -n "${seen[$token]+x}" ]] && continue
      seen[$token]=1
      printf '%s\n' "$token"
    done
  done
}

# profile_resolve <name> —— 把 token 展开为工具标识（处理 @group 与 backend:spec）
# 输出到 SELECTED_TOOLS；无匹配的 token 报错。
declare -ga SELECTED_TOOLS=()

profile_resolve() {
  local name="$1" token id group backend spec matched
  SELECTED_TOOLS=()

  while IFS= read -r token; do
    [[ -n "$token" ]] || continue
    case "$token" in
      @*)
        group="${token#@}"
        matched=0
        for id in "${CAT_ORDER[@]}"; do
          if [[ "${CAT_GROUP[$id]}" == "$group" ]]; then
            matched=1
            SELECTED_TOOLS+=("$id")
          fi
        done
        (( matched == 1 )) || { log_error "profile [$name] 引用了空分组：$token"; return 1; }
        ;;
      *:*)
        backend="${token%%:*}"
        spec="${token#*:}"
        case "$backend" in
          apt|npm|snap|winget|builtin) ;;
          *) log_error "profile [$name] 的 $token 后端非法（应为 apt/npm/snap/winget/builtin）"; return 1 ;;
        esac
        [[ -n "$spec" ]] || { log_error "profile [$name] 的 $token 缺少包名"; return 1; }
        id="$(printf '%s' "$spec" | tr 'A-Z' 'a-z' | tr -c 'a-z0-9_-' '-')"
        while [[ "$id" == -* ]]; do id="${id:1}"; done
        while [[ "$id" == *- ]]; do id="${id%?}"; done
        catalog_define_adhoc "$id" "$backend" "$spec" "" "profile 内联：$token" || {
          log_error "profile [$name] 无法注册内联工具：$token"; return 1
        }
        SELECTED_TOOLS+=("$id")
        ;;
      *)
        [[ -n "${CAT_TYPE[$token]+x}" ]] || { log_error "profile [$name] 引用了未知工具：$token"; return 1; }
        SELECTED_TOOLS+=("$token")
        ;;
    esac
  done < <(profile_tokens "$name")

  (( ${#SELECTED_TOOLS[@]} > 0 )) || { log_error "profile [$name] 未选择任何工具"; return 1; }
  local -A seen=()
  local -a out=()
  for id in "${SELECTED_TOOLS[@]}"; do
    [[ -n "${seen[$id]+x}" ]] && continue
    seen[$id]=1
    out+=("$id")
  done
  SELECTED_TOOLS=("${out[@]}")
}
