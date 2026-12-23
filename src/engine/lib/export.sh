#!/usr/bin/env bash
# src/engine/lib/export.sh —— 导出当前机器状态为部署 JSON（export 动词）
# ---------------------------------------------------------------------------
# 用途：换机器复刻。扫描 catalog，把已安装的 package 与已记录的 config
#       汇总成一份可直接使用的 src/deployments/exported.json，并附带导出时
#       生效的参数（供新机器核对 src/config/user.env）。
# 不要加 set -e。
# ---------------------------------------------------------------------------

EXPORT_OUTPUT="${EXPORT_OUTPUT:-$PROJECT_DIR/src/deployments/exported.json}"

_export_params_json() {
  local first=1 key val
  printf '{'
  for key in MIRROR_APT_URL MIRROR_APT_PORTS_URL MIRROR_SKIP_APT \
             MIRROR_SKIP_APT_UPDATE APT_UPGRADE \
             PROXY_ENABLED PROXY_HOST PROXY_PORT PROXY_TEST_URL \
             PROXY_CONNECT_TIMEOUT PROXY_MAX_TIME NO_PROXY \
             GIT_USER_NAME GIT_USER_EMAIL SSH_KEY_TYPE JOURNALD_MAX_USE \
             NODE_VERSION NODE_LTS_MAJOR NVM_VERSION NPM_REGISTRY; do
    val="${!key-}"
    [[ -n "$val" ]] || continue
    (( first )) || printf ','
    first=0
    printf '"%s":"%s"' "$(json_escape "$key")" "$(json_escape "$val")"
  done
  printf '}'
}

# export_run —— 扫描 catalog 并写出部署 JSON
export_run() {
  local -a installed=() config_ids=()
  local id
  log_section "export：把当前机器状态导出为部署清单"

  for id in "${CAT_ORDER[@]}"; do
    if [[ "${CAT_TYPE[$id]}" == config ]]; then
      if state_has "$id"; then
        config_ids+=("$id")
        installed+=("$id")
      fi
    else
      if _engine_tool_installed "$id"; then
        installed+=("$id")
      fi
    fi
  done

  if (( ${#installed[@]} == 0 )); then
    log_warn "未发现已安装的工具或已应用的配置，未生成 profile"
    log_warn "先执行一次 install，或用 --pick 指定要导出的选择"
    return 1
  fi

  log_info "已安装的 catalog 条目：$(( ${#installed[@]} - ${#config_ids[@]} )) 个包 + ${#config_ids[@]} 个配置动作"

  # 按 catalog 原始顺序输出，保证 profile 解析结果与当前一致
  local -a ordered=()
  for id in "${CAT_ORDER[@]}"; do
    local i
    for i in "${installed[@]}"; do
      [[ "$i" == "$id" ]] && { ordered+=("$id"); break; }
    done
  done

  mkdir -p -- "$(dirname -- "$EXPORT_OUTPUT")" \
    || { log_error "无法创建目录：$(dirname -- "$EXPORT_OUTPUT")"; return 1; }

  local base profile_name tmp
  base="$(basename -- "$EXPORT_OUTPUT")"
  profile_name="${base%.json}"
  [[ "$profile_name" == "$base" ]] && profile_name="${base%.conf}"
  tmp="$(mktemp "${EXPORT_OUTPUT}.XXXXXX")" \
    || { log_error "无法创建临时文件"; return 1; }

  {
    printf '{\n'
    printf '  "schema_version": 1,\n'
    printf '  "kind": "deployment",\n'
    printf '  "name": "%s",\n' "$(json_escape "$profile_name")"
    printf '  "desc": "由 export 生成（%s 项）",\n' "${#ordered[@]}"
    printf '  "extends": "",\n'
    printf '  "tools": %s,\n' "$(json_string_array "${ordered[@]}")"
    printf '  "params": %s\n' "$(_export_params_json)"
    printf '}\n'
  } >"$tmp" || { rm -f -- "$tmp"; log_error "写入失败：$tmp"; return 1; }

  chmod 644 -- "$tmp" 2>/dev/null || true
  if ! mv -f -- "$tmp" "$EXPORT_OUTPUT"; then
    rm -f -- "$tmp"
    log_error "无法写入：$EXPORT_OUTPUT"
    return 1
  fi

  log_ok "已导出 ${#ordered[@]} 项 → $EXPORT_OUTPUT"
  log_info "新机器复刻：cp src/config/user.env.example src/config/user.env（按导出参数核对）"
  log_info "            ./src/bin/setup.sh install --profile $profile_name"
  printf '\n%s\n' "导出的 profile（${#ordered[@]} 项）："
  local item
  for item in "${ordered[@]}"; do
    printf '  %-14s %s\n' "$item" "${CAT_DESC[$item]:-}"
  done
  return 0
}
