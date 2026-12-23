#!/usr/bin/env bash
# src/engine/actions/git.sh —— 配置 git 身份与代理（~/.gitconfig）
# 接口：action_git_apply | action_git_remove | action_git_verify <id>
# 由 engine.sh 的 action_dispatch 惰性 source；不要加 set -e，不要调用 setup_traps。
#
# 依赖 catalog 中的 [git-cli]（apt 安装 git）；本动作不安装包。
#
# 参数（src/config/user.env）：
#   GIT_USER_NAME   留空则 warning 后跳过（不覆盖现有身份）
#   GIT_USER_EMAIL  留空则 warning 后跳过
#   PROXY_ENABLED   默认 true；为 true 时写 http.proxy/https.proxy
#   PROXY_HOST/PORT 留空自动推导（复用 util.sh 的 resolve_proxy_endpoint）
#
# remove 语义：把代理键还原为「本动作首次改写前」的原值（记录在
#   $STATE_DIR/actions/git/），原本不存在的键则 unset；绝不删除用户身份
#   （user.name/email）。

# 首次改写代理键前记录原值，供 remove 还原；已有记录不覆盖（保留最早的原值）。
_git_record_original() {
  local dir="$1" key="$2" cur
  [[ -f "$dir/$key.orig" ]] && return 0
  if cur=$(git_cfg_get "$key"); then
    printf '%s\n' "$cur" >"$dir/$key.orig"
  else
    return 0
  fi
}

# --global 的实际写入路径：~/.gitconfig，或已存在 XDG 配置且 ~/.gitconfig 缺失时写 XDG。
_git_global_config_path() {
  local xdg="${XDG_CONFIG_HOME:-$HOME/.config}/git/config"
  if [[ ! -e "$HOME/.gitconfig" && -f "$xdg" ]]; then
    printf '%s\n' "$xdg"
  else
    printf '%s\n' "$HOME/.gitconfig"
  fi
}

# 清理/还原 git 代理键，保留身份配置。
# require_record=1 时只在存在 apply 留下的状态目录时才动作，
# 避免 PROXY_ENABLED=false 的 apply 误删用户手工设置的代理。
_git_restore_proxy() {
  local id="$1" require_record="${2:-0}" key cur rc=0 dir orig
  dir="$STATE_DIR/actions/git"
  if (( require_record == 1 )) && [[ ! -d "$dir" ]]; then
    log_debug "[$id] 无 git 代理原值记录，跳过代理键清理"
    return 0
  fi
  for key in http.proxy https.proxy; do
    orig="$dir/$key.orig"
    if [[ -f "$orig" ]]; then
      cur=$(cat -- "$orig")
      run_step "git config 还原 $key" git config --global "$key" "$cur" || rc=1
    else
      cur=$(git_cfg_get "$key" || true)
      if [[ -n "$cur" ]]; then
        run_step "git config --unset $key" git config --global --unset "$key" || rc=1
      else
        log_debug "[$id] $key 本就不存在"
      fi
    fi
  done
  if (( rc != 0 )); then
    log_error "[$id] 部分 git 代理键移除失败"
    return 1
  fi
  [[ ! -d "$dir" ]] || rm -rf -- "$dir"
  return 0
}

action_git_apply() {
  local id="$1" cur key dir
  : "${PROXY_ENABLED:=true}"
  : "${PROXY_HOST:=}"
  : "${PROXY_PORT:=}"

  if ! cmd_exists git; then
    log_error "[$id] git 不可用；请先安装其依赖 git-cli"
    return 1
  fi

  if [[ -n "${GIT_USER_NAME:-}" ]]; then
    cur=$(git_cfg_get user.name || true)
    if [[ "$cur" != "$GIT_USER_NAME" || "${FORCE:-0}" == 1 ]]; then
      register_rollback "$(_git_global_config_path)" || return 1
      run_step "git config user.name" git config --global user.name "$GIT_USER_NAME" || return 1
    else
      log_info "[$id] user.name 已是预期值，跳过"
    fi
  else
    log_warn "[$id] GIT_USER_NAME 未设置：跳过 git 全局 user.name 配置；请执行："
    log_command 'git config --global user.name "你的姓名"'
  fi

  if [[ -n "${GIT_USER_EMAIL:-}" ]]; then
    cur=$(git_cfg_get user.email || true)
    if [[ "$cur" != "$GIT_USER_EMAIL" || "${FORCE:-0}" == 1 ]]; then
      register_rollback "$(_git_global_config_path)" || return 1
      run_step "git config user.email" git config --global user.email "$GIT_USER_EMAIL" || return 1
    else
      log_info "[$id] user.email 已是预期值，跳过"
    fi
  else
    log_warn "[$id] GIT_USER_EMAIL 未设置：跳过 git 全局 user.email 配置；请执行："
    log_command 'git config --global user.email "your-email@example.com"'
  fi

  if [[ "$PROXY_ENABLED" != true ]]; then
    _git_restore_proxy "$id" 1 || return 1
    log_info "[$id] 代理未启用，已清理本工具配置的 git 代理键"
    return 0
  fi

  local rc
  if resolve_proxy_endpoint; then
    [[ -n "$PROXY_SOURCE_IP" ]] && log_info "[$id] 自动使用代理主机 $RESOLVED_PROXY_HOST（来自 $PROXY_SOURCE_IP）"
  else
    rc=$?
    case "$rc" in
      1) log_error "[$id] 无法检测当前 IPv4；请显式设置 PROXY_HOST" ;;
      2) log_error "[$id] PROXY_PORT 必须是 1-65535 的端口号（当前：${PROXY_PORT:-<空>}）" ;;
      3) log_error "[$id] PROXY_HOST 必须是主机名、IP，或带方括号的 IPv6 地址" ;;
      *) log_error "[$id] 无法解析代理地址" ;;
    esac
    return "$rc"
  fi
  ensure_proxy_host_reachable "$RESOLVED_PROXY_HOST" "$RESOLVED_PROXY_PORT" "$PROXY_SOURCE_IP" || return 1

  dir="$(state_action_dir git)" || return 1
  for key in http.proxy https.proxy; do
    cur=$(git_cfg_get "$key" || true)
    if [[ "$cur" != "$RESOLVED_PROXY_URL" || "${FORCE:-0}" == 1 ]]; then
      _git_record_original "$dir" "$key" || return 1
      register_rollback "$(_git_global_config_path)" || return 1
      run_step "git config $key" git config --global "$key" "$RESOLVED_PROXY_URL" || return 1
    else
      log_info "[$id] $key 已是预期值，跳过"
    fi
  done
  log_ok "[$id] git 配置完成（代理 $RESOLVED_PROXY_URL）"
}

action_git_remove() {
  local id="$1"
  if ! cmd_exists git; then
    log_info "[$id] git 不可用，无需还原代理键"
    return 0
  fi
  _git_restore_proxy "$id" 0 || return 1
  log_ok "[$id] 已还原 git 代理配置（保留 user.name/user.email）"
}

action_git_verify() {
  local id="$1" key cur rc=0
  if ! cmd_exists git; then
    log_error "[$id] git 不可用"
    return 1
  fi

  # 身份校验：只有配置了期望值才校验（未配置时 apply 本就跳过该项）。
  if [[ -n "${GIT_USER_NAME:-}" ]]; then
    cur=$(git_cfg_get user.name || true)
    if [[ "$cur" == "$GIT_USER_NAME" ]]; then
      log_debug "[$id] user.name=$cur"
    else
      log_error "[$id] user.name 不匹配：${cur:-<空>} != $GIT_USER_NAME"
      rc=1
    fi
  else
    log_info "[$id] 未配置 GIT_USER_NAME，跳过 user.name 校验"
  fi

  if [[ -n "${GIT_USER_EMAIL:-}" ]]; then
    cur=$(git_cfg_get user.email || true)
    if [[ "$cur" == "$GIT_USER_EMAIL" ]]; then
      log_debug "[$id] user.email=$cur"
    else
      log_error "[$id] user.email 不匹配：${cur:-<空>} != $GIT_USER_EMAIL"
      rc=1
    fi
  else
    log_info "[$id] 未配置 GIT_USER_EMAIL，跳过 user.email 校验"
  fi

  : "${PROXY_ENABLED:=true}"
  if [[ "$PROXY_ENABLED" != true ]]; then
    log_ok "[$id] 代理未启用，跳过代理键校验"
    (( rc == 0 )) || return 1
    log_ok "[$id] git 配置校验通过"
    return 0
  fi

  if ! resolve_proxy_endpoint 2>/dev/null; then
    log_warn "[$id] 无法推导代理地址，跳过代理键校验"
    (( rc == 0 )) || return 1
    log_ok "[$id] git 配置校验通过"
    return 0
  fi
  for key in http.proxy https.proxy; do
    cur=$(git_cfg_get "$key" || true)
    if [[ "$cur" == "$RESOLVED_PROXY_URL" ]]; then
      log_debug "[$id] $key=$cur"
    else
      log_error "[$id] $key 不匹配：${cur:-<空>} != $RESOLVED_PROXY_URL"
      rc=1
    fi
  done
  (( rc == 0 )) || return 1
  log_ok "[$id] git 配置校验通过"
}

# status：git 身份与代理键状态（只读）
action_git_status() {
  local id="$1" name email proxy=""
  name="$(git_cfg_get user.name 2>/dev/null || true)"
  email="$(git_cfg_get user.email 2>/dev/null || true)"
  proxy="$(git_cfg_get http.proxy 2>/dev/null || true)"
  if [[ -z "$name" && -z "$email" && -z "$proxy" ]]; then
    printf '    %-22s %s\n' "$id" "未配置"
    return 0
  fi
  local -a parts=()
  [[ -n "$name" ]] && parts+=("name=$name")
  [[ -n "$email" ]] && parts+=("email=$email")
  [[ -n "$proxy" ]] && parts+=("proxy=$proxy")
  printf '    %-22s %s\n' "$id" "${parts[*]}"
}
