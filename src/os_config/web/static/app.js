"use strict";

// 所有服务端文本一律通过 textContent 写入，避免把数据当 HTML 解析。
const S = {
  catalog: [],
  catalogById: new Map(),
  profiles: [],
  paramGroups: [],
  selection: new Set(),
  params: {},
  latestVersions: {},
  latestFetching: false,
  resetParams: new Set(),
  originalParams: {},
  defaults: {},
  secrets: {},
  clearSecretsApplied: new Set(),
  planTimer: null,
  planSeq: 0,
  lastPlan: null,
  running: false,
  starting: false,
  toolFilter: "all",
  toolCollapsed: new Set(),
  historyRuns: [],
  viewingHistory: false,
  logFilter: "",
  results: new Map(),
  resultPick: [],
  activeRunId: null,
  viewedRunId: null,
  eventSource: null,
  retries: 0,
  installed: [],
  catalogTools: [],
  rollingBack: false,
  mainTab: "tools",
  tab: "results",
  collapsedGroups: new Set(),
  logGroups: new Map(),
  logLineTotal: 0,
  logLines: [],
  lastFocus: null,
  listModalName: "",
  listDeleteArmed: false,
  listDeleteTimer: null,
  listSaving: false,
  listLastFocus: null,
};

const MAIN_TABS = ["tools", "runs"];
const TABS = ["results", "log", "history"];

function $(id) {
  return document.getElementById(id);
}

function clear(node) {
  while (node.firstChild) node.removeChild(node.firstChild);
}

function setMainTab(name) {
  if (MAIN_TABS.indexOf(name) === -1) return;
  S.mainTab = name;
  MAIN_TABS.forEach((tab) => {
    const button = $(tab + "-tab");
    const panel = $("panel-" + tab);
    const active = tab === name;
    if (button) {
      button.classList.toggle("is-active", active);
      button.setAttribute("aria-selected", active ? "true" : "false");
      button.tabIndex = active ? 0 : -1;
    }
    if (panel) panel.hidden = !active;
  });
}

function setTab(name) {
  if (TABS.indexOf(name) === -1) return;
  const changed = S.tab !== name;
  S.tab = name;
  TABS.forEach((tab) => {
    const button = $(tab + "-tab");
    const panel = $("panel-" + tab);
    const active = tab === name;
    if (button) {
      button.classList.toggle("is-active", active);
      button.setAttribute("aria-selected", active ? "true" : "false");
      button.tabIndex = active ? 0 : -1;
    }
    if (panel) panel.hidden = !active;
  });
  if (changed && name === "history") refreshHistory();
  if (changed && name === "log" && $("autoscroll").checked) {
    const log = $("log");
    log.scrollTop = log.scrollHeight;
    S.logGroups.forEach((group) => {
      group.body.scrollTop = group.body.scrollHeight;
    });
  }
}

function make(tag, text, cls) {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = String(text);
  if (cls) node.className = cls;
  return node;
}

function toast(message, kind) {
  const box = make("div", message, "toast " + (kind || "info"));
  $("toasts").appendChild(box);
  window.setTimeout(() => {
    if (box.parentNode) box.parentNode.removeChild(box);
  }, 4500);
}

async function api(method, path, body) {
  const opts = { method: method, headers: {}, credentials: "same-origin" };
  if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  let res;
  try {
    res = await fetch(path, opts);
  } catch (err) {
    toast("无法连接本机服务，请确认 ui.sh 仍在运行", "error");
    throw err;
  }
  if (res.status === 401) {
    toast("请通过 ui.sh 打开", "error");
    throw new Error("unauthorized");
  }
  let data = null;
  try {
    data = await res.json();
  } catch (err) {
    data = null;
  }
  if (!res.ok) {
    const message = data && data.error ? data.error : "HTTP " + res.status;
    toast(message, "error");
    throw new Error(message);
  }
  return data;
}

function stripToken() {
  const url = new URL(window.location.href);
  if (url.searchParams.has("token")) {
    url.searchParams.delete("token");
    const query = url.searchParams.toString();
    window.history.replaceState(null, "", url.pathname + (query ? "?" + query : "") + url.hash);
  }
}

function defaultProfileTools() {
  const profile = S.profiles.find((p) => p.name === "default");
  return profile && Array.isArray(profile.tools) ? profile.tools.slice() : [];
}

function catalogId(token) {
  return token.indexOf(":") === -1;
}

function selectedCatalogIds() {
  const ids = new Set();
  S.selection.forEach((token) => {
    if (catalogId(token)) ids.add(token);
  });
  return ids;
}

function statusLabel(status, phase) {
  const labels = {
    ok: "成功",
    failed: "失败",
    skipped: "跳过",
    planned: "待执行",
    not_run: "未执行",
    running: "执行中",
  };
  if (phase === "verify") {
    const verify = {
      ok: "通过",
      failed: "未通过",
      skipped: "跳过",
      planned: "待执行",
      not_run: "未执行",
      running: "执行中",
    };
    return verify[status] || status || "未执行";
  }
  return labels[status] || status || "未执行";
}

// 与服务端 normalize_adhoc_id / 引擎 _catalog_valid_pkg_spec 保持一致：
// 包名不得以 - 开头，不得含空白。
const ADHOC_RE = /^(apt|npm|snap):([A-Za-z0-9@][A-Za-z0-9._+/@=:~-]*)$/;

function validAdhocToken(token) {
  const match = ADHOC_RE.exec(String(token || "").trim());
  return Boolean(match && !match[2].startsWith("-"));
}

// 与服务端 normalize_adhoc_id 保持一致：spec 小写后把非法字符替换为 "-"。
function normalizeAdhocId(token) {
  const match = ADHOC_RE.exec(String(token || "").trim());
  if (!match || match[2].startsWith("-")) return null;
  const ident = match[2].toLowerCase().replace(/[^a-z0-9_-]/g, "-").replace(/^-+|-+$/g, "");
  return ident || null;
}

// 选择项（含内联包）先占位，再追加已经产生结果的工具，避免重复。
function selectionResultIds(selection, toolIds) {
  const ids = [];
  const seen = new Set();
  const add = (id) => {
    if (!id || seen.has(id)) return;
    seen.add(id);
    ids.push(id);
  };
  (selection || []).forEach((token) => {
    add(catalogId(token) ? token : normalizeAdhocId(token));
  });
  (toolIds || []).forEach(add);
  return ids;
}

function canLoadHistory(running) {
  return !running;
}

const GROUP_LABELS = {
  core: "基础组件", archive: "压缩归档", transfer: "传输与同步", network: "网络连接",
  netutil: "网络诊断", security: "安全与加密", system: "系统工具", systool: "系统效率",
  config: "环境与配置", development: "编译与构建", devtool: "调试与数据库", runtime: "运行时环境",
  editor: "编辑器", remote: "远程协作", ai: "AI 编程助手", misc: "其他", "内联包": "内联包",
};

function groupLabel(key) {
  return GROUP_LABELS[key] || key || "其他";
}

function groupSelectionState(ids, selectedSet) {
  const list = Array.isArray(ids) ? ids : [];
  let count = 0;
  list.forEach((id) => { if (selectedSet.has(id)) count += 1; });
  return {
    total: list.length,
    selected: count,
    checked: list.length > 0 && count === list.length,
    indeterminate: count > 0 && count < list.length,
  };
}

function filterCatalogTools(tools, opts) {
  const o = opts || {};
  const query = String(o.query || "").trim().toLowerCase();
  const mode = o.mode || "all";
  const selected = o.selected || new Set();
  const installed = o.installed || new Set();
  return (Array.isArray(tools) ? tools : []).filter((tool) => {
    if (!tool || !tool.id) return false;
    if (mode === "selected" && !selected.has(tool.id)) return false;
    if (mode === "installed" && !installed.has(tool.id)) return false;
    if (!query) return true;
    const haystack = (tool.id + " " + (tool.desc || "") + " " + groupLabel(tool.group)).toLowerCase();
    return haystack.indexOf(query) !== -1;
  });
}

const VERB_LABELS = { install: "安装", update: "更新", remove: "卸载", verify: "校验", status: "状态" };

function verbLabel(verb) {
  return VERB_LABELS[verb] || verb || "安装";
}

function historyRunSummary(run) {
  const r = run || {};
  const rc = r.rc === null || r.rc === undefined ? null : Number(r.rc);
  const state = rc === null ? "warn" : (rc === 0 ? "ok" : "fail");
  const badge = rc === null ? "未结束" : (rc === 0 ? "成功" : "失败 rc=" + rc);
  const stats = [];
  if (Number(r.ok) > 0) stats.push("成功 " + Number(r.ok));
  if (Number(r.skipped) > 0) stats.push("跳过 " + Number(r.skipped));
  if (Number(r.failed) > 0) stats.push("失败 " + Number(r.failed));
  const picks = Array.isArray(r.pick) ? r.pick.filter(Boolean) : [];
  const head = picks.slice(0, 4).join("、");
  return {
    state: state,
    badge: badge,
    verbText: verbLabel(r.verb),
    statsText: stats.join(" · "),
    pickText: picks.length > 4 ? head + " 等 " + picks.length + " 项" : head,
  };
}

function filterLogLines(lines, query) {
  const q = String(query || "").trim().toLowerCase();
  const list = Array.isArray(lines) ? lines : [];
  if (!q) return list.slice();
  return list.filter((line) => String(line).toLowerCase().indexOf(q) !== -1);
}

function modifiedParamCount(params, resetCount) {
  return Object.keys(params || {}).length + (Number(resetCount) || 0);
}

function _historyEntry(run) {
  const item = run || {};
  const raw = String(item.started || "");
  const pad = (n) => String(n).padStart(2, "0");
  const parsed = raw ? new Date(raw) : null;
  if (parsed && !isNaN(parsed.getTime())) {
    return {
      run: item,
      date: parsed.getFullYear() + "-" + pad(parsed.getMonth() + 1) + "-" + pad(parsed.getDate()),
      time: pad(parsed.getHours()) + ":" + pad(parsed.getMinutes()) + ":" + pad(parsed.getSeconds()),
      ts: parsed.getTime(),
    };
  }
  const m = String(item.run_id || "").match(/^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})/);
  if (m) {
    return { run: item, date: m[1] + "-" + m[2] + "-" + m[3], time: m[4] + ":" + m[5] + ":" + m[6], ts: NaN };
  }
  return { run: item, date: "未知日期", time: "—", ts: NaN };
}

// 按本地日期分组（日期新的在前，未知日期垫底），组内按开始时间倒序。
function groupHistoryByDate(runs) {
  const groups = new Map();
  (Array.isArray(runs) ? runs : []).forEach((run) => {
    const entry = _historyEntry(run);
    if (!groups.has(entry.date)) groups.set(entry.date, []);
    groups.get(entry.date).push(entry);
  });
  const keys = Array.from(groups.keys()).sort((a, b) => {
    if (a === "未知日期" || b === "未知日期") return a === b ? 0 : (a === "未知日期" ? 1 : -1);
    return b.localeCompare(a);
  });
  return keys.map((date) => ({
    date: date,
    items: groups.get(date).sort((x, y) => {
      if (!isNaN(x.ts) && !isNaN(y.ts) && x.ts !== y.ts) return y.ts - x.ts;
      return String(y.run.started || y.run.run_id || "").localeCompare(String(x.run.started || x.run.run_id || ""));
    }),
  }));
}

function joinLogLines(lines) {
  return lines.join("\n");
}

// 日志按到达顺序入队；超出上限时丢弃最旧的，保证复制/下载仍是原始时间序。
function appendLogLine(lines, line, limit) {
  lines.push(line);
  if (limit > 0 && lines.length > limit) {
    lines.splice(0, lines.length - limit);
  }
  return lines;
}

function logFileName(runId) {
  return "os-config-" + (runId || "log") + ".log";
}

// ---------- 工具清单 ----------

function renderPreset() {
  const select = $("preset");
  clear(select);
  const none = make("option", "自定义选择");
  none.value = "";
  select.appendChild(none);
  const builtinGroup = document.createElement("optgroup");
  builtinGroup.label = "内置预设";
  const customGroup = document.createElement("optgroup");
  customGroup.label = "我的清单";
  S.profiles.forEach((profile) => {
    const option = make("option", profile.name + (profile.desc ? " — " + profile.desc : ""));
    option.value = profile.name;
    if (profile.custom) customGroup.appendChild(option);
    else builtinGroup.appendChild(option);
  });
  select.appendChild(builtinGroup);
  if (customGroup.childNodes.length) select.appendChild(customGroup);
}

function customProfiles(profiles) {
  return (Array.isArray(profiles) ? profiles : []).filter((p) => p && p.custom);
}

function summarizeTokens(tokens, limit) {
  const list = Array.isArray(tokens) ? tokens.filter(Boolean) : [];
  const max = limit || 12;
  if (list.length <= max) return list.join("、");
  return list.slice(0, max).join("、") + " 等 " + list.length + " 项";
}

function installedIds() {
  return new Set(S.installed.map((entry) => entry.id).filter(Boolean));
}

function isToolGroupOpen(groupName, query) {
  if (query || S.toolFilter !== "all") return true;
  return !S.toolCollapsed.has(groupName);
}

function toolGroupHead(groupName, ids, open, forcedOpen) {
  const head = make("div", null, "tool-group-head");
  const toggle = make("button", null, "tool-group-toggle");
  toggle.type = "button";
  toggle.setAttribute("aria-expanded", open ? "true" : "false");
  if (forcedOpen) {
    toggle.disabled = true;
    toggle.title = "搜索或筛选时分组自动展开";
  }
  toggle.appendChild(make("span", open ? "∨" : ">", "group-chevron"));
  toggle.appendChild(make("span", groupLabel(groupName), "tool-group-title"));
  const st = groupSelectionState(ids, S.selection);
  toggle.appendChild(make("span", st.selected + "/" + st.total, "tool-group-count"));
  toggle.addEventListener("click", () => {
    const list = $("tool-list");
    const top = list.scrollTop;
    if (open) S.toolCollapsed.add(groupName);
    else S.toolCollapsed.delete(groupName);
    renderTools();
    list.scrollTop = top;
  });
  head.appendChild(toggle);

  if (ids.length) {
    const label = make("label", null, "group-check");
    const box = document.createElement("input");
    box.type = "checkbox";
    box.checked = st.checked;
    box.indeterminate = st.indeterminate;
    box.disabled = isBusy();
    box.title = "选中/取消本组当前显示的 " + ids.length + " 项";
    box.addEventListener("change", () => {
      if (isBusy()) return;
      const turnOn = box.checked;
      ids.forEach((id) => {
        if (turnOn) S.selection.add(id);
        else S.selection.delete(id);
      });
      renderTools();
      selectionChanged();
    });
    label.appendChild(box);
    label.appendChild(make("span", "全选", "group-check-text"));
    head.appendChild(label);
  }
  return head;
}

function filteredCatalog() {
  return filterCatalogTools(S.catalog, {
    query: $("search").value,
    mode: S.toolFilter,
    selected: S.selection,
    installed: installedIds(),
  });
}

function toolRow(tool) {
  const line = make("label", null, "tool-row" + (S.selection.has(tool.id) ? " is-selected" : ""));
  const box = document.createElement("input");
  box.type = "checkbox";
  box.value = tool.id;
  box.checked = S.selection.has(tool.id);
  box.disabled = isBusy();
  box.addEventListener("change", () => {
    if (box.checked) S.selection.add(tool.id);
    else S.selection.delete(tool.id);
    line.classList.toggle("is-selected", box.checked);
    if (S.toolFilter !== "all") {
      renderTools();
    } else {
      syncToolGroupStates();
    }
    selectionChanged();
  });
  line.appendChild(box);
  const text = make("span", null, "tool-text");
  text.appendChild(make("span", tool.id, "tool-id"));
  if (tool.desc) text.appendChild(make("span", tool.desc, "tool-desc"));
  line.appendChild(text);
  const tags = make("span", null, "tool-tags");
  if (installedIds().has(tool.id)) tags.appendChild(make("span", "已安装", "installed-tag"));
  if (tool.sudo) tags.appendChild(make("span", "sudo", "sudo-tag"));
  if (tags.childNodes.length) line.appendChild(tags);
  return line;
}

// 单个勾选时只同步各组的全选状态与计数，不重建列表，保留焦点与滚动位置。
function syncToolGroupStates() {
  const byGroup = new Map();
  filteredCatalog().forEach((tool) => {
    const name = tool.group || "其他";
    if (!byGroup.has(name)) byGroup.set(name, []);
    byGroup.get(name).push(tool.id);
  });
  $("tool-list").querySelectorAll(".tool-group[data-group]").forEach((section) => {
    const ids = byGroup.get(section.getAttribute("data-group")) || [];
    const st = groupSelectionState(ids, S.selection);
    const count = section.querySelector(".tool-group-count");
    if (count) count.textContent = st.selected + "/" + st.total;
    const box = section.querySelector(".group-check input");
    if (box) {
      box.checked = st.checked;
      box.indeterminate = st.indeterminate;
    }
  });
}

function renderTools() {
  const list = $("tool-list");
  const scrollTop = list.scrollTop;
  const query = ($("search").value || "").trim().toLowerCase();
  const forcedOpen = Boolean(query || S.toolFilter !== "all");
  clear(list);
  const groups = new Map();
  filteredCatalog().forEach((tool) => {
    const name = tool.group || "其他";
    if (!groups.has(name)) groups.set(name, []);
    groups.get(name).push(tool);
  });
  groups.forEach((tools, groupName) => {
    const open = isToolGroupOpen(groupName, query);
    const section = make("div", null, "tool-group");
    section.setAttribute("data-group", groupName);
    section.appendChild(toolGroupHead(groupName, tools.map((t) => t.id), open, forcedOpen));
    if (open) {
      const body = make("div", null, "tool-group-body");
      tools.forEach((tool) => body.appendChild(toolRow(tool)));
      section.appendChild(body);
    }
    list.appendChild(section);
  });
  const adhoc = Array.from(S.selection).filter((token) =>
    !catalogId(token) && (!query || token.toLowerCase().indexOf(query) !== -1));
  if (adhoc.length) {
    const section = make("div", null, "tool-group");
    section.setAttribute("data-group", "内联包");
    section.appendChild(toolGroupHead("内联包", adhoc, true, forcedOpen));
    const body = make("div", null, "tool-group-body");
    adhoc.forEach((token) => {
      const line = make("label", null, "tool-row is-selected");
      const box = document.createElement("input");
      box.type = "checkbox";
      box.value = token;
      box.checked = true;
      box.disabled = isBusy();
      box.addEventListener("change", () => {
        if (!box.checked) S.selection.delete(token);
        renderTools();
        selectionChanged();
      });
      line.appendChild(box);
      line.appendChild(make("span", token, "tool-id"));
      body.appendChild(line);
    });
    section.appendChild(body);
    list.appendChild(section);
  }
  if (!groups.size && !adhoc.length) {
    const msg = query ? "没有匹配的工具，可调整搜索词或筛选范围"
      : (S.toolFilter === "selected" ? "尚未选择任何工具"
        : (S.toolFilter === "installed" ? "当前没有已记录安装的工具" : "暂无工具"));
    list.appendChild(make("p", msg, "empty-hint"));
  }
  list.scrollTop = scrollTop;
  updateToolToolbar();
}

function updateToolToolbar() {
  const visible = visibleIds();
  const allOn = visible.length > 0 && visible.every((id) => S.selection.has(id));
  const selectAll = $("select-all");
  if (selectAll) {
    selectAll.textContent = allOn ? "全不选" : "全选";
    selectAll.disabled = isBusy() || !visible.length;
  }
  const selectNone = $("select-none");
  if (selectNone) selectNone.disabled = isBusy() || !S.selection.size;
  $("selection-count").textContent = "已选 " + S.selection.size;
  $("filter-selected").textContent = "已选 (" + S.selection.size + ")";
  $("filter-installed").textContent = "已安装 (" + installedIds().size + ")";
  document.querySelectorAll(".filter-chip[data-filter]").forEach((btn) => {
    const active = btn.getAttribute("data-filter") === S.toolFilter;
    btn.classList.toggle("is-on", active);
    btn.setAttribute("aria-pressed", active ? "true" : "false");
  });
  const shown = visible.length;
  const total = S.catalog.length;
  $("visible-scope").textContent = shown === total ? "共 " + total + " 项" : "显示 " + shown + " / " + total + " 项";
}

function visibleIds() {
  return filteredCatalog().map((tool) => tool.id);
}

function selectionChanged(resetPreset) {
  if (resetPreset !== false) $("preset").value = "";
  updateToolToolbar();
  updateRunButton();
  renderParams();
  schedulePlan(300);
}

function defaultValue(field) {
  if (Object.prototype.hasOwnProperty.call(S.defaults, field.key)) return S.defaults[field.key];
  return "";
}

function isLatestVersion(value) {
  return String(value === undefined || value === null ? "" : value).trim().toLowerCase() === "latest";
}

function schedulePlan(delay) {
  window.clearTimeout(S.planTimer);
  S.planTimer = window.setTimeout(runPlan, delay === undefined ? 300 : delay);
}

// 顶栏下拉框里选中的动词（install / update / remove / verify / status）。
function selectedVerb() {
  const value = $("verb") ? $("verb").value : "install";
  return ["install", "update", "remove", "verify", "status"].includes(value) ? value : "install";
}

async function runPlan() {
  if (isBusy()) return;
  const pick = Array.from(S.selection);
  if (!pick.length) {
    S.lastPlan = null;
    renderPlan(null);
    return;
  }
  const seq = ++S.planSeq;
  try {
    const data = await api("POST", "/api/plan", { verb: selectedVerb(), pick: pick });
    if (seq !== S.planSeq) return;
    S.lastPlan = data;
    renderPlan(data);
  } catch (err) {
    if (seq === S.planSeq) renderPlan(null);
  }
}

function renderPlan(data) {
  const box = $("plan-summary");
  clear(box);
  const banner = $("dep-banner");
  if (!data) {
    box.appendChild(make("span", S.selection.size ? "计划生成失败" : "未选择任何工具", "hint"));
    banner.hidden = true;
    return;
  }
  const items = data.items || [];
  if (!items.length) {
    box.appendChild(make("span", "未选择任何工具", "hint"));
  }
  const deps = [];
  items.forEach((item) => {
    const dep = !item.selected && item.required_by && item.required_by.length;
    const chip = make("span", null, "plan-chip" + (dep ? " is-dep" : ""));
    chip.appendChild(make("span", item.id, "plan-id"));
    if (item.selected) {
      chip.appendChild(make("span", "主动", "tag tag-selected"));
    } else if (dep) {
      const by = item.required_by.join("、");
      chip.appendChild(make("span", "依赖", "tag tag-dep"));
      chip.title = "由 " + by + " 依赖引入";
      deps.push(item.id + "（由 " + by + " 依赖引入）");
    }
    if (item.status && item.status !== "planned") {
      chip.appendChild(make("span", item.status, "plan-status status-" + item.status));
    }
    box.appendChild(chip);
  });
  if (deps.length) {
    banner.hidden = false;
    banner.textContent = "依赖引入 " + deps.length + " 项：" + deps.join("；");
    banner.title = banner.textContent;
  } else {
    banner.hidden = true;
  }
}

// ---------- 参数 ----------

function visibleGroups() {
  const ids = selectedCatalogIds();
  return S.paramGroups.filter((group) => (group.tools || []).some((tool) => ids.has(tool)));
}

function allSecretKeys() {
  const keys = [];
  S.paramGroups.forEach((group) => {
    (group.fields || []).forEach((field) => {
      if (field.secret) keys.push(field.key);
    });
  });
  return keys;
}

function currentValue(field) {
  if (Object.prototype.hasOwnProperty.call(S.params, field.key)) return S.params[field.key];
  if (field.secret) return "";
  return Object.prototype.hasOwnProperty.call(S.originalParams, field.key)
    ? S.originalParams[field.key]
    : "";
}

function updateParamBadge() {
  const badge = $("param-count");
  const count = modifiedParamCount(S.params, S.resetParams.size);
  badge.hidden = count === 0;
  badge.textContent = "已修改 " + count;
}

function updateFetchVersionsBtn() {
  const btn = $("fetch-versions-btn");
  if (!btn) return;
  const show = visibleGroups().some((g) => (g.fields || []).some((f) => f.allow_latest));
  btn.hidden = !show;
  btn.disabled = S.latestFetching;
  btn.textContent = S.latestFetching ? "查询中…" : "获取最新版本";
}

async function fetchLatestVersions() {
  if (S.latestFetching) return;
  S.latestFetching = true;
  updateFetchVersionsBtn();
  try {
    const data = await api("POST", "/api/versions/latest", {
      params: S.params,
      force: true,
    });
    (data.items || []).forEach((item) => {
      if (item && item.key) S.latestVersions[item.key] = item;
    });
  } catch (err) {
    // 接口错误 toast 已由 api() 提示
  } finally {
    S.latestFetching = false;
    renderParams();
  }
}

function renderParams() {
  const box = $("params");
  clear(box);
  const groups = visibleGroups();
  const hasSecret = groups.some((g) => (g.fields || []).some((f) => f.secret));
  $("clear-secrets-wrap").hidden = !hasSecret;
  updateParamBadge();
  updateFetchVersionsBtn();
  if (!groups.length) {
    const empty = make("div", null, "params-empty");
    empty.appendChild(make("p", "所选工具没有需要调整的参数", "params-empty-title"));
    empty.appendChild(make("p", "可直接使用下方执行选项运行；选择 Node.js、Git、代理、镜像源等工具时会在这里显示对应参数。", "hint"));
    box.appendChild(empty);
    return;
  }
  groups.forEach((group) => {
    const section = make("details", null, "param-group");
    section.open = !S.collapsedGroups.has(group.id);
    section.appendChild(make("summary", group.title || group.id, "param-group-title"));
    section.addEventListener("toggle", () => {
      if (section.open) S.collapsedGroups.delete(group.id);
      else S.collapsedGroups.add(group.id);
    });
    (group.fields || []).forEach((field) => {
      const line = make("div", null, "param-row");
      const label = make("label", field.label || field.key, "param-label");
      label.setAttribute("for", "param-" + field.key);
      line.appendChild(label);
      let input;
      if (field.type === "select" && Array.isArray(field.options)) {
        input = document.createElement("select");
        field.options.forEach((opt) => {
          const option = make("option", opt.label || opt.value || opt);
          option.value = opt.value !== undefined ? opt.value : opt;
          input.appendChild(option);
        });
      } else {
        input = document.createElement("input");
        input.type = field.secret ? "password" : (field.type || "text");
        if (field.placeholder) input.placeholder = field.placeholder;
        if (field.secret) input.autocomplete = "new-password";
      }
      input.id = "param-" + field.key;
      if (!field.secret) {
        input.value = currentValue(field);
      } else if (Object.prototype.hasOwnProperty.call(S.params, field.key)) {
        // 重新渲染时保留用户刚输入、尚未提交的口令。
        input.value = S.params[field.key];
        if (S.clearSecretsApplied.has(field.key) && S.secrets[field.key]) {
          input.placeholder = "将清除已保存的口令";
        }
      } else if (S.clearSecretsApplied.has(field.key) && S.secrets[field.key]) {
        input.placeholder = "将清除已保存的口令";
      } else if (Object.prototype.hasOwnProperty.call(S.secrets, field.key) && S.secrets[field.key]) {
        input.placeholder = "已设置（输入新值以覆盖）";
      }
      const commitInput = () => {
        S.resetParams.delete(field.key);
        if (field.secret && input.value === "") {
          delete S.params[field.key];
        } else if (!field.secret && input.value === defaultValue(field)) {
          delete S.params[field.key];
        } else {
          S.params[field.key] = input.value;
        }
        updateParamBadge();
      };
      input.addEventListener("input", () => {
        commitInput();
        if (syncVersionMode) syncVersionMode(input.value);
      });

      let syncVersionMode = null;
      if (field.allow_latest) {
        // 允许「最新版本 / 指定版本」切换的版本参数：分段按钮 + 输入框 + 动态说明
        const wrap = make("div", null, "version-field");
        const switchBox = make("div", null, "version-switch");
        switchBox.setAttribute("role", "group");
        switchBox.setAttribute("aria-label", (field.label || field.key) + "方式");
        const btnLatest = make("button", "最新版本", "seg-btn");
        btnLatest.type = "button";
        const btnPin = make("button", "指定版本", "seg-btn");
        btnPin.type = "button";
        switchBox.appendChild(btnLatest);
        switchBox.appendChild(btnPin);
        wrap.appendChild(switchBox);
        wrap.appendChild(input);
        const hint = make("div", null, "version-hint");
        wrap.appendChild(hint);
        const latestRow = make("div", null, "version-latest-row");
        wrap.appendChild(latestRow);
        line.appendChild(wrap);

        const renderLatestRow = () => {
          clear(latestRow);
          const info = S.latestVersions[field.key];
          if (!info) {
            latestRow.appendChild(make("span", S.latestFetching
              ? "正在查询远端最新版本…"
              : "远端最新版：点击右上角「获取最新版本」查询"));
            return;
          }
          if (info.error) {
            latestRow.appendChild(make("span", "最新版查询失败：" + info.error, "is-error"));
            return;
          }
          latestRow.appendChild(make("span", "npm 最新版：" + info.latest));
          const cur = input.value.trim().replace(/^v/, "");
          const sameVersion = !isLatestVersion(input.value) && cur === String(info.latest).replace(/^v/, "");
          const useBtn = make("button", sameVersion ? "当前已是此版本" : "填入 " + info.latest, "ghost tiny");
          useBtn.type = "button";
          useBtn.disabled = sameVersion;
          useBtn.addEventListener("click", () => {
            lastSpecific = info.latest;
            input.value = info.latest;
            commitInput();
            syncVersionMode(input.value);
          });
          latestRow.appendChild(useBtn);
        };

        let lastSpecific = isLatestVersion(input.value) ? defaultValue(field) : input.value;
        syncVersionMode = (value) => {
          const latest = isLatestVersion(value);
          btnLatest.classList.toggle("is-on", latest);
          btnPin.classList.toggle("is-on", !latest);
          btnLatest.setAttribute("aria-pressed", latest ? "true" : "false");
          btnPin.setAttribute("aria-pressed", latest ? "false" : "true");
          input.disabled = latest;
          input.placeholder = latest ? "latest" : (field.placeholder || "");
          hint.textContent = latest
            ? "跟随最新版（latest）：已安装时「安装」会跳过，升级到最新请用「更新」动词或勾选强制重装。"
            : "锁定到指定版本号；仓库默认版本为 " + (defaultValue(field) || field.placeholder || "—") + "。";
          renderLatestRow();
        };
        btnLatest.addEventListener("click", () => {
          if (!isLatestVersion(input.value) && input.value) lastSpecific = input.value;
          input.value = "latest";
          commitInput();
          syncVersionMode(input.value);
        });
        btnPin.addEventListener("click", () => {
          if (isLatestVersion(input.value)) {
            input.value = lastSpecific || defaultValue(field) || field.placeholder || "";
            commitInput();
          }
          syncVersionMode(input.value);
          input.focus();
        });
        syncVersionMode(input.value);
      } else if (field.hint) {
        const wrap = make("div", null, "field-stack");
        wrap.appendChild(input);
        wrap.appendChild(make("div", field.hint, "version-hint"));
        line.appendChild(wrap);
      } else {
        line.appendChild(input);
      }
      const reset = make("button", "恢复默认", "ghost tiny");
      reset.type = "button";
      reset.addEventListener("click", () => {
        delete S.params[field.key];
        S.resetParams.add(field.key);
        updateParamBadge();
        input.value = field.secret ? "" : defaultValue(field);
        if (field.secret) {
          input.placeholder = S.clearSecretsApplied.has(field.key) && S.secrets[field.key]
            ? "将清除已保存的口令"
            : "保存后恢复为默认";
        } else if (syncVersionMode) {
          syncVersionMode(input.value);
        }
      });
      line.appendChild(reset);
      section.appendChild(line);
    });
    box.appendChild(section);
  });
}

function applyClearSecrets(enabled) {
  const keys = allSecretKeys();
  if (enabled) {
    keys.forEach((key) => {
      if (!Object.prototype.hasOwnProperty.call(S.params, key)) {
        S.params[key] = "";
        S.clearSecretsApplied.add(key);
      }
    });
    renderParams();
  } else {
    keys.forEach((key) => {
      if (S.clearSecretsApplied.has(key) && S.params[key] === "") delete S.params[key];
    });
    S.clearSecretsApplied.clear();
    renderParams();
  }
}

// ---------- sudo ----------

async function renderSudo(verbose) {
  const badge = $("sudo-badge");
  badge.textContent = "检测中…";
  try {
    const data = await api("POST", "/api/sudo/check", {});
    // Windows 没有 sudo 预授权概念（需要提权时由引擎自行走 UAC），徽标整体隐藏。
    if (data.platform === "nt") {
      badge.hidden = true;
      return;
    }
    badge.hidden = false;
    if (!data.sudo) {
      badge.textContent = "无 sudo 命令";
      badge.className = "pill sudo-pill warn";
      badge.title = "系统中未找到 sudo，点击可重新检测";
    } else if (data.available) {
      badge.textContent = "sudo 已授权";
      badge.className = "pill sudo-pill ok";
      badge.title = "sudo 授权有效，点击可重新检测";
      if (verbose) toast("sudo 授权状态正常", "ok");
    } else {
      badge.textContent = "sudo 未授权";
      badge.className = "pill sudo-pill warn";
      badge.title = "需要提权前请在终端执行 sudo -v，然后点击此徽标刷新";
      if (verbose) toast("请在终端执行 sudo -v 授权后，再点击此徽标刷新", "warn");
    }
  } catch (err) {
    badge.textContent = "sudo 未知";
    badge.className = "pill sudo-pill warn";
    if (verbose) toast("sudo 状态检测失败", "error");
  }
}

// ---------- 运行与事件 ----------

function isBusy() {
  return S.running || S.starting;
}

function updateRunButton() {
  const verb = selectedVerb();
  const btn = $("run-btn");
  btn.disabled = isBusy() || S.selection.size === 0;
  btn.textContent = verbLabel(verb) + "所选" + (S.selection.size ? " (" + S.selection.size + ")" : "");
  btn.className = verb === "remove" ? "danger" : "primary";
}

function updateButtons() {
  $("plan-btn").disabled = isBusy();
  updateRunButton();
}

function updateSelectionControls() {
  const busy = isBusy();
  ["preset", "adhoc-input", "adhoc-add", "manage-lists-btn"].forEach((id) => {
    const control = $(id);
    if (control) control.disabled = busy;
  });
  $("tool-list").querySelectorAll("input[type=checkbox]").forEach((box) => {
    box.disabled = busy;
  });
  updateToolToolbar();
}

function setRunning(running) {
  S.running = running;
  $("run-state").textContent = running ? "运行中" : "空闲";
  $("run-state").className = "pill " + (running ? "busy" : "");
  updateButtons();
  updateSelectionControls();
  updateHistoryAvailability();
  if (!running) {
    $("log-state").hidden = true;
    $("current-item").hidden = true;
  } else {
    $("log-state").hidden = false;
  }
}

function clearLog() {
  clear($("log"));
  S.logGroups = new Map();
  S.logLineTotal = 0;
  S.logLines = [];
  S.logFilter = "";
  const input = $("log-filter");
  if (input) input.value = "";
}

function applyLogFilter() {
  const q = S.logFilter.trim().toLowerCase();
  S.logGroups.forEach((group) => {
    let visible = 0;
    Array.from(group.body.querySelectorAll(".log-line")).forEach((line) => {
      const hit = !q || (line.textContent || "").toLowerCase().indexOf(q) !== -1;
      line.hidden = !hit;
      if (hit) visible += 1;
    });
    group.section.hidden = q !== "" && visible === 0;
    if (q) group.section.open = true;
    group.count.textContent = q ? visible + "/" + group.lines : String(group.lines);
  });
}

const MAX_LOG_LINES = 5000;

// 与服务端 _LOG_ITEM_RE 一致：`[INFO] [git] ...` 的第一段才是条目 id。
const LOG_ITEM_RE = /^\[(?:INFO|OK|WARN|ERROR|DEBUG)\]\s+\[([A-Za-z0-9][A-Za-z0-9_-]*)\]/;

function logIdFromLine(line) {
  const match = LOG_ITEM_RE.exec(line || "");
  return match ? match[1] : null;
}

function logGroup(toolId) {
  const key = toolId || "";
  const existing = S.logGroups.get(key);
  if (existing) return existing;
  const section = make("details", null, "log-group");
  section.open = true;
  if (toolId) section.setAttribute("data-tool", toolId);
  const title = make("summary", null, "log-group-title");
  title.appendChild(make("span", toolId || "未归属", "log-group-name"));
  const count = make("span", "0", "log-group-count");
  title.appendChild(count);
  const body = make("div", null, "log-group-body");
  section.appendChild(title);
  section.appendChild(body);
  $("log").appendChild(section);
  const group = { section: section, body: body, count: count, lines: 0 };
  S.logGroups.set(key, group);
  return group;
}

function appendLog(line, cls, toolId) {
  appendLogLine(S.logLines, line, MAX_LOG_LINES);
  const group = logGroup(toolId);
  const row = make("span", line, "log-line" + (cls ? " " + cls : ""));
  group.body.appendChild(row);
  group.lines += 1;
  S.logLineTotal += 1;
  group.count.textContent = String(group.lines);
  if ($("autoscroll").checked) {
    group.body.scrollTop = group.body.scrollHeight;
    $("log").scrollTop = $("log").scrollHeight;
  }
  trimLog();
  if (S.logFilter.trim()) applyLogFilter();
}

function trimLog() {
  while (S.logLineTotal > MAX_LOG_LINES) {
    const section = $("log").querySelector(".log-group");
    if (!section) break;
    const line = section.querySelector(".log-line");
    if (!line) {
      section.remove();
      continue;
    }
    const key = section.getAttribute("data-tool") || "";
    const group = S.logGroups.get(key);
    line.remove();
    S.logLineTotal -= 1;
    if (group) {
      group.lines -= 1;
      group.count.textContent = String(group.lines);
      if (!group.lines) {
        group.section.remove();
        S.logGroups.delete(key);
      }
    }
  }
}

function collectLogLines() {
  return filterLogLines(S.logLines, S.logFilter);
}

function handleItem(event) {
  const id = event.id;
  if (!id) return;
  if (event.event === "item_start") {
    const indicator = $("current-item");
    indicator.textContent = (event.phase === "verify" ? "校验 " : "执行 ") + id;
    indicator.hidden = false;
    return;
  }
  if (event.event !== "item_end") return;
  const phase = event.phase === "verify" ? "verify" : "install";
  const entry = S.results.get(id) || { install: null, verify: null };
  entry[phase] = event.status || "failed";
  S.results.set(id, entry);
  renderResults();
}

function clearRollbackBanner() {
  const panel = $("results").closest(".panel");
  if (!panel) return;
  const old = panel.querySelector(".rollback-banner");
  if (old) old.remove();
}

function showRollback(event) {
  S.rollingBack = true;
  const panel = $("results").closest(".panel");
  if (!panel) return;
  clearRollbackBanner();
  const banner = make("div", "已回滚：安装失败，以下变更已撤销", "rollback-banner");
  panel.insertBefore(banner, panel.firstChild);
}

function resultIds() {
  return selectionResultIds(S.resultPick, Array.from(S.results.keys()));
}

function renderSummary(ids) {
  const counts = { ok: 0, skipped: 0, failed: 0, pending: 0 };
  ids.forEach((id) => {
    const entry = S.results.get(id) || {};
    if (entry.install === "failed" || entry.verify === "failed") counts.failed += 1;
    else if (entry.install === "ok" || entry.verify === "ok") counts.ok += 1;
    else if (entry.install === "skipped" || entry.verify === "skipped") counts.skipped += 1;
    else counts.pending += 1;
  });
  const parts = ["成功 " + counts.ok];
  if (counts.skipped) parts.push("跳过 " + counts.skipped);
  if (counts.failed) parts.push("失败 " + counts.failed);
  if (counts.pending) parts.push("未执行 " + counts.pending);
  $("result-summary").textContent = parts.join(" · ");
  $("results-count").textContent = String(ids.length);
  const tab = $("results-tab");
  if (counts.failed) tab.setAttribute("data-state", "failed");
  else if (counts.ok && !counts.pending) tab.setAttribute("data-state", "ok");
  else tab.removeAttribute("data-state");
}

function renderResults() {
  const body = $("results");
  const scroller = $("results-scroll");
  const scrollTop = scroller ? scroller.scrollTop : 0;
  clear(body);
  updateHistoryBanner();
  const ids = resultIds();
  renderSummary(ids);
  if (!ids.length) {
    const row = document.createElement("tr");
    const cell = make("td", "尚未选择工具", "hint");
    cell.colSpan = 3;
    row.appendChild(cell);
    body.appendChild(row);
    if (scroller) scroller.scrollTop = scrollTop;
    return;
  }
  ids.forEach((id) => {
    const entry = S.results.get(id) || { install: null, verify: null };
    const row = document.createElement("tr");
    const idCell = make("td", null, "result-id-cell");
    idCell.appendChild(make("span", id, "result-id"));
    row.appendChild(idCell);
    const install = entry.install || "not_run";
    const verify = entry.verify || "not_run";
    const installCell = make("td", null, "status-cell");
    installCell.appendChild(make("span", statusLabel(install), "status status-" + install));
    const verifyCell = make("td", null, "status-cell");
    verifyCell.appendChild(make("span", statusLabel(verify, "verify"), "status status-" + verify));
    row.appendChild(installCell);
    row.appendChild(verifyCell);
    if (install === "failed" || verify === "failed") {
      row.className = "failed-row";
      const jumpButton = make("button", "日志", "tiny ghost log-jump");
      jumpButton.type = "button";
      jumpButton.setAttribute("aria-label", "在日志中定位 " + id);
      jumpButton.addEventListener("click", () => highlightLog(id));
      idCell.appendChild(jumpButton);
      row.addEventListener("click", (ev) => {
        if (ev.target.closest("button")) return;
        highlightLog(id);
      });
    }
    body.appendChild(row);
  });
  if (scroller) scroller.scrollTop = scrollTop;
}

function highlightLog(id) {
  const needle = "[" + id + "]";
  // 跳转到指定工具日志前先清除过滤条件，避免目标行或分组处于隐藏状态导致定位失效。
  if (S.logFilter) {
    S.logFilter = "";
    $("log-filter").value = "";
    applyLogFilter();
  }
  const group = S.logGroups.get(id);
  const lines = Array.from($("log").querySelectorAll(".log-line"));
  lines.forEach((line) => line.classList.remove("highlight"));
  const matches = lines.filter((line) => {
    if (group && group.body.contains(line)) return true;
    return (line.textContent || "").indexOf(needle) !== -1;
  });
  matches.forEach((line) => {
    line.classList.add("highlight");
    const owner = line.closest(".log-group");
    if (owner) owner.open = true;
  });
  if (matches.length) {
    setMainTab("runs");
    setTab("log");
    matches[0].scrollIntoView({ block: "center" });
  } else {
    toast("日志中没有找到 " + needle);
  }
}

function finishRun(event) {
  const ids = resultIds();
  ids.forEach((id) => {
    const entry = S.results.get(id) || { install: null, verify: null };
    if (!entry.install) entry.install = "not_run";
    if (!entry.verify) entry.verify = "not_run";
    S.results.set(id, entry);
  });
  renderResults();
  setRunning(false);
  setMainTab("runs");
  setTab("results");
  schedulePlan(0);
  if (S.eventSource) S.eventSource.close();
  S.eventSource = null;
  toast(event && event.rc === 0 ? "执行完成" : "执行结束，请查看结果", event && event.rc === 0 ? "ok" : "warn");
  refreshHistory();
  refreshInstalled();
}

function handlePlanEvent(event) {
  if (!event || !event.ids) return;
  if (!S.lastPlan) {
    renderPlan({ items: (event.ids || []).map((id) => ({ id: id, selected: true, required_by: [], status: "running" })) });
  }
}

function connectEvents(runId) {
  if (S.eventSource) {
    S.eventSource.close();
    S.eventSource = null;
  }
  const target = runId || S.activeRunId;
  const source = target
    ? new EventSource("/api/events?run_id=" + encodeURIComponent(target))
    : new EventSource("/api/events");
  S.eventSource = source;
  source.addEventListener("open", () => {
    S.retries = 0;
    setRunning(true);
  });
  source.addEventListener("log", (ev) => {
    const data = JSON.parse(ev.data);
    appendLog(data.line, "", data.id);
  });
  source.addEventListener("plan", (ev) => {
    handlePlanEvent(JSON.parse(ev.data));
  });
  source.addEventListener("item", (ev) => {
    handleItem(JSON.parse(ev.data));
  });
  source.addEventListener("rollback", (ev) => {
    showRollback(JSON.parse(ev.data));
  });
  source.addEventListener("done", (ev) => {
    let data = {};
    try {
      data = JSON.parse(ev.data);
    } catch (err) {
      data = {};
    }
    finishRun(data);
  });
  source.onerror = () => {
    source.close();
    if (S.eventSource === source) S.eventSource = null;
    if (!S.running || S.retries >= 5) return;
    S.retries += 1;
    const delay = Math.min(30000, 1000 * Math.pow(2, S.retries));
    window.setTimeout(() => connectEvents(S.activeRunId), delay);
  };
}

async function startRun(verb, pickOverride) {
  if (isBusy()) return;
  const pick = pickOverride ? Array.from(pickOverride) : Array.from(S.selection);
  if (!pick.length) {
    toast("请先选择工具", "warn");
    return;
  }
  const body = {
    verb: verb,
    pick: pick,
    params: S.params,
    reset_params: Array.from(S.resetParams),
    keep_going: $("keep-going").checked,
    verify_after: $("verify-after").checked,
    force: $("force").checked,
  };
  if (verb === "remove") body.confirm = true;
  S.starting = true;
  updateButtons();
  updateSelectionControls();
  updateHistoryAvailability();
  try {
    const data = await api("POST", "/api/run", body);
    clearLog();
    clearRollbackBanner();
    S.results = new Map();
    S.resultPick = pick.slice();
    S.rollingBack = false;
    S.viewingHistory = false;
    renderResults();
    if (S.historyRuns.length) renderHistoryList();
    $("current-item").hidden = true;
    S.activeRunId = data.run_id;
    S.viewedRunId = data.run_id;
    setRunning(true);
    setMainTab("runs");
    setTab("log");
    connectEvents(S.activeRunId);
    toast("已开始执行：" + data.run_id, "ok");
  } catch (err) {
    /* toast 已由 api() 处理 */
  } finally {
    S.starting = false;
    updateButtons();
    updateSelectionControls();
    updateHistoryAvailability();
  }
}

// ---------- 卸载 ----------

async function refreshInstalled() {
  try {
    const data = await api("GET", "/api/installed");
    S.installed = data.entries || [];
    S.catalogTools = data.catalog_tools || [];
  } catch (err) {
    S.installed = [];
    S.catalogTools = [];
  }
  renderTools();
}

function removeTargets() {
  const byId = new Map();
  S.installed.forEach((entry) => {
    if (!entry.id) return;
    byId.set(entry.id, {
      id: entry.id,
      action: entry.action || "",
      artifacts: entry.artifacts || [],
    });
  });
  S.catalogTools.forEach((tool) => {
    if (!tool.id || byId.has(tool.id)) return;
    if (tool.type !== "config" && !(tool.artifacts || []).length) return;
    byId.set(tool.id, {
      id: tool.id,
      action: tool.action || "",
      artifacts: tool.artifacts || [],
    });
  });
  return Array.from(byId.values());
}

function openModal() {
  S.lastFocus = document.activeElement;
  $("confirm-modal").hidden = false;
  if ($("app")) $("app").inert = true;
  $("confirm-cancel").focus();
}

// 统一的确认弹窗：确认后执行 onOk（一般是启动一次运行）。
function openConfirmModal(text, onOk) {
  $("confirm-text").textContent = text;
  openModal();
  $("confirm-ok").onclick = async () => {
    closeModal();
    await onOk();
  };
}

function closeModal() {
  $("confirm-modal").hidden = true;
  if ($("app")) $("app").inert = false;
  if (S.lastFocus && typeof S.lastFocus.focus === "function") S.lastFocus.focus();
  S.lastFocus = null;
}

// 顶栏动词选了 remove 时：用当前选中的工具走统一确认弹窗。
function runRemoveWithConfirm(pick) {
  if (!pick.length) {
    toast("请先选择要卸载的工具", "warn");
    return;
  }
  const targets = new Map(removeTargets().map((entry) => [entry.id, entry]));
  const details = pick.map((id) => {
    const entry = targets.get(id);
    const artifacts = entry && entry.artifacts && entry.artifacts.length
      ? "（产物：" + entry.artifacts.join("、") + "）" : "";
    return id + artifacts;
  });
  openConfirmModal("将卸载 " + pick.length + " 项：" + details.join("；") + "。该操作会删除已安装包或已写入的配置，确认继续？",
    () => startRun("remove", pick));
}

// ---------- 历史 ----------

function updateHistoryAvailability() {
  const enabled = canLoadHistory(isBusy());
  $("history").querySelectorAll(".history-row").forEach((button) => {
    button.disabled = !enabled;
    button.title = enabled ? (button.dataset.runId || "") : "执行中无法回看历史";
  });
}

async function refreshHistory() {
  try {
    const runs = await api("GET", "/api/history");
    S.historyRuns = Array.isArray(runs) ? runs : [];
    renderHistoryList();
  } catch (err) {
    /* toast 已由 api() 处理 */
  }
}

function renderHistoryList() {
  const box = $("history");
  if (!box) return;
  clear(box);
  if (!S.historyRuns.length) {
    box.appendChild(make("p", "暂无历史记录", "hint"));
    return;
  }
  groupHistoryByDate(S.historyRuns).forEach((group) => {
    const section = make("div", null, "history-group");
    const header = make("div", group.date, "history-date");
    header.appendChild(make("span", group.items.length + " 次", "history-count"));
    section.appendChild(header);
    group.items.forEach((entry) => {
      const run = entry.run;
      const info = historyRunSummary(run);
      const viewing = S.viewingHistory && S.viewedRunId === run.run_id;
      const button = make("button", null, "history-row" + (viewing ? " is-viewing" : ""));
      button.type = "button";
      button.dataset.runId = run.run_id || "";
      const top = make("div", null, "history-row-top");
      const left = make("div", null, "history-left");
      left.appendChild(make("span", entry.time, "history-id"));
      left.appendChild(make("span", info.verbText, "history-verb"));
      left.appendChild(make("span", info.badge, "history-badge is-" + info.state));
      top.appendChild(left);
      if (info.statsText) top.appendChild(make("span", info.statsText, "history-meta"));
      button.appendChild(top);
      if (info.pickText) button.appendChild(make("div", info.pickText, "history-pick"));
      button.addEventListener("click", () => {
        if (!canLoadHistory(isBusy())) return;
        loadHistory(run.run_id);
      });
      section.appendChild(button);
    });
    box.appendChild(section);
  });
  updateHistoryAvailability();
}

function updateHistoryBanner() {
  const banner = $("history-banner");
  if (!banner) return;
  if (!S.viewingHistory || !S.viewedRunId) {
    banner.hidden = true;
    return;
  }
  banner.hidden = false;
  clear(banner);
  banner.appendChild(make("span", "正在回看历史记录：" + S.viewedRunId, "history-banner-text"));
  const btn = make("button", "退出回看", "ghost tiny");
  btn.type = "button";
  btn.addEventListener("click", exitHistoryView);
  banner.appendChild(btn);
}

function exitHistoryView() {
  S.viewingHistory = false;
  S.viewedRunId = null;
  S.resultPick = Array.from(S.selection);
  S.results = new Map();
  S.rollingBack = false;
  clearRollbackBanner();
  clearLog();
  renderResults();
  renderHistoryList();
  toast("已退出历史回看");
}

async function loadHistory(runId) {
  if (!canLoadHistory(isBusy())) {
    toast("执行中无法回看历史", "warn");
    return;
  }
  try {
    const data = await api("GET", "/api/history/" + encodeURIComponent(runId));
    S.resultPick = (data.meta && Array.isArray(data.meta.pick)) ? data.meta.pick.slice() : [];
    S.results = new Map();
    S.rollingBack = false;
    S.viewedRunId = runId;
    S.viewingHistory = true;
    clearRollbackBanner();
    (data.events || []).forEach((event) => {
      if (event.event === "item_end" && event.id) {
        const entry = S.results.get(event.id) || { install: null, verify: null };
        entry[event.phase === "verify" ? "verify" : "install"] = event.status || "failed";
        S.results.set(event.id, entry);
      }
      if (event.event === "rollback") S.rollingBack = true;
    });
    renderResults();
    renderTools();
    clearLog();
    (data.log || "").split("\n").forEach((line) => {
      if (line) appendLog(line, "", logIdFromLine(line));
    });
    $("log").scrollTop = 0;
    renderHistoryList();
    setMainTab("runs");
    setTab("results");
    toast("已载入历史：" + runId);
  } catch (err) {
    /* toast 已由 api() 处理 */
  }
}

// ---------- 日志导出 ----------

async function copyLog() {
  try {
    await navigator.clipboard.writeText(joinLogLines(collectLogLines()));
    toast("日志已复制", "ok");
  } catch (err) {
    toast("复制失败，请手动选择日志", "error");
  }
}

function downloadLog() {
  const blob = new Blob([joinLogLines(collectLogLines())], { type: "text/plain;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = logFileName(S.viewedRunId);
  document.body.appendChild(anchor);
  anchor.click();
  document.body.removeChild(anchor);
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

// ---------- 自定义清单管理 ----------

function applyProfileSelection(profile) {
  if (!profile || isBusy()) return;
  const tools = Array.isArray(profile.tools) ? profile.tools : [];
  const usable = tools.filter((t) => typeof t === "string" && (t.indexOf(":") !== -1 || S.catalogById.has(t)));
  S.selection = new Set(usable);
  if (usable.length !== tools.length) toast("清单中部分工具已不在当前 catalog，已跳过", "warn");
  collapseUnselectedGroups();
  renderTools();
  selectionChanged(false);
  $("preset").value = profile.name;
}

async function refreshProfiles(preferredPreset) {
  const keep = preferredPreset !== undefined ? preferredPreset : $("preset").value;
  const cat = await api("GET", "/api/catalog");
  S.profiles = cat.profiles || [];
  renderPreset();
  if (keep && S.profiles.some((p) => p.name === keep)) $("preset").value = keep;
}

function selectListInModal(name) {
  S.listModalName = name || "";
  S.listDeleteArmed = false;
  window.clearTimeout(S.listDeleteTimer);
  const item = customProfiles(S.profiles).find((p) => p.name === S.listModalName);
  $("list-name").value = item ? item.name : "";
  $("list-desc").value = item ? (item.desc || "") : "";
  renderListModal();
}

function renderListModal() {
  const itemsBox = $("list-items");
  clear(itemsBox);
  const customs = customProfiles(S.profiles);
  if (!customs.length) {
    itemsBox.appendChild(make("p", "还没有自定义清单。勾选工具后，在右侧起个名字保存即可。", "list-empty"));
  }
  customs.forEach((item) => {
    const btn = make("button", null, "list-item" + (item.name === S.listModalName ? " is-active" : ""));
    btn.type = "button";
    const title = make("div", null, "list-item-title");
    title.appendChild(make("span", item.name));
    title.appendChild(make("span", (item.tools || []).length + " 项", "list-item-meta"));
    btn.appendChild(title);
    if (item.desc) btn.appendChild(make("div", item.desc, "list-item-desc"));
    btn.addEventListener("click", () => selectListInModal(item.name));
    itemsBox.appendChild(btn);
  });

  const builtinBox = $("list-builtin-items");
  clear(builtinBox);
  S.profiles.filter((p) => !p.custom).forEach((p) => {
    const row = make("div", null, "list-builtin-item");
    const head = make("div", p.name + "（" + ((p.tools || []).length) + " 项）");
    head.style.color = "var(--text)";
    row.appendChild(head);
    if (p.desc) row.appendChild(make("div", p.desc));
    builtinBox.appendChild(row);
  });

  const current = customs.find((p) => p.name === S.listModalName) || null;
  const picked = Array.from(S.selection);
  $("list-current-summary").textContent = "已选 " + picked.length + " 项"
    + (picked.length ? "：" + summarizeTokens(picked, 12) : "");
  $("list-apply-btn").hidden = !current || isBusy();
  $("list-save-btn").textContent = current ? "保存名称与说明" : "保存当前勾选为新清单";
  $("list-overwrite-btn").hidden = !current || isBusy();
  $("list-delete-btn").hidden = !current;
  $("list-delete-btn").textContent = S.listDeleteArmed ? "再点一次确认删除" : "删除清单";
  $("list-apply-btn").disabled = S.listSaving || isBusy();
  $("list-save-btn").disabled = S.listSaving;
  $("list-overwrite-btn").disabled = S.listSaving || isBusy();
  $("list-delete-btn").disabled = S.listSaving;
}

function openListModal() {
  S.listLastFocus = document.activeElement;
  $("list-modal").hidden = false;
  if ($("app")) $("app").inert = true;
  const activePreset = $("preset").value;
  const activeCustom = customProfiles(S.profiles).find((p) => p.name === activePreset);
  selectListInModal(activeCustom ? activeCustom.name : "");
  $("list-name").focus();
  refreshProfiles(activePreset).then(() => {
    if ($("list-modal").hidden) return;
    if (S.listModalName && !customProfiles(S.profiles).some((p) => p.name === S.listModalName)) {
      S.listModalName = "";
    }
    renderListModal();
  }).catch(() => {});
}

function closeListModal() {
  $("list-modal").hidden = true;
  window.clearTimeout(S.listDeleteTimer);
  S.listDeleteArmed = false;
  if ($("app") && $("confirm-modal").hidden) $("app").inert = false;
  if (S.listLastFocus && typeof S.listLastFocus.focus === "function") S.listLastFocus.focus();
  S.listLastFocus = null;
}

function sameToolSet(a, b) {
  const left = (Array.isArray(a) ? a : []).slice().sort();
  const right = (Array.isArray(b) ? b : []).slice().sort();
  return left.length === right.length && left.every((v, i) => v === right[i]);
}

async function saveListFromModal(overwriteTools) {
  if (S.listSaving) return;
  const current = customProfiles(S.profiles).find((p) => p.name === S.listModalName) || null;
  const name = $("list-name").value.trim();
  const desc = $("list-desc").value.trim();
  if (!name) {
    toast("请填写清单名称", "warn");
    $("list-name").focus();
    return;
  }
  const body = { name: name, desc: desc };
  if (!current || overwriteTools) {
    body.tools = Array.from(S.selection);
    if (!body.tools.length) {
      toast("当前未勾选任何工具，无法保存到清单", "warn");
      return;
    }
  }
  S.listSaving = true;
  renderListModal();
  try {
    const res = current
      ? await api("PUT", "/api/lists/" + encodeURIComponent(current.name), body)
      : await api("POST", "/api/lists", body);
    const saved = res.list;
    const keepValue = (!current || overwriteTools || sameToolSet(saved.tools, Array.from(S.selection)))
      ? saved.name
      : ($("preset").value === current.name ? "" : $("preset").value);
    await refreshProfiles(keepValue);
    selectListInModal(saved.name);
    toast(current ? "已保存清单「" + saved.name + "」" : "已新建清单「" + saved.name + "」", "ok");
  } catch (err) {
    // api() 已弹出具体错误提示
  } finally {
    S.listSaving = false;
    if (!$("list-modal").hidden) renderListModal();
  }
}

async function deleteSelectedListFromModal() {
  const name = S.listModalName;
  if (!name || S.listSaving) return;
  if (!S.listDeleteArmed) {
    S.listDeleteArmed = true;
    renderListModal();
    S.listDeleteTimer = window.setTimeout(() => {
      S.listDeleteArmed = false;
      if (!$("list-modal").hidden) renderListModal();
    }, 4000);
    return;
  }
  S.listSaving = true;
  renderListModal();
  try {
    await api("DELETE", "/api/lists/" + encodeURIComponent(name));
    S.listDeleteArmed = false;
    await refreshProfiles($("preset").value === name ? "" : $("preset").value);
    selectListInModal("");
    toast("已删除清单「" + name + "」", "ok");
  } catch (err) {
    // api() 已弹出具体错误提示
  } finally {
    S.listSaving = false;
    if (!$("list-modal").hidden) renderListModal();
  }
}

// ---------- 引导 ----------

async function bootstrap() {
  stripToken();
  try {
    const cat = await api("GET", "/api/catalog");
    const st = await api("GET", "/api/state");
    S.catalog = cat.catalog || [];
    S.catalogById = new Map(S.catalog.map((tool) => [tool.id, tool]));
    S.profiles = cat.profiles || st.profiles || [];
    S.paramGroups = cat.param_groups || [];
    S.secrets = st.secrets || {};
    S.originalParams = Object.assign({}, st.params || {});
    S.defaults = st.defaults || {};
    const selection = st.selection || {};
    const tools = Array.isArray(selection.tools) ? selection.tools : defaultProfileTools();
    S.selection = new Set([].concat(tools, selection.adhoc || []));
    S.resultPick = Array.from(S.selection);
    collapseUnselectedGroups();
    if (selection.verb && ["install", "update", "remove", "verify", "status"].indexOf(selection.verb) !== -1) {
      $("verb").value = selection.verb;
    }
    renderPreset();
    const selSorted = Array.from(S.selection).sort();
    const matchedProfile = S.profiles.find((p) => {
      const pt = (p.tools || []).slice().sort();
      return pt.length === selSorted.length && pt.every((v, i) => v === selSorted[i]);
    });
    if (matchedProfile) $("preset").value = matchedProfile.name;
    renderTools();
    renderParams();
    renderResults();
    setRunning(!!st.running);
    renderSudo();
    refreshInstalled();
    refreshHistory();
    schedulePlan(0);
    if (st.running) {
      S.viewedRunId = st.current && st.current.run_id;
      setMainTab("runs");
      setTab("log");
      connectEvents(st.current && st.current.run_id);
    }
  } catch (err) {
    setRunning(false);
  }
}

function addAdhoc() {
  if (isBusy()) return;
  const input = $("adhoc-input");
  const token = (input.value || "").trim();
  if (!validAdhocToken(token)) {
    toast("格式应为 apt:/npm:/snap: 加包名，例如 apt:jq", "warn");
    return;
  }
  if (S.selection.has(token)) {
    toast("已在清单中：" + token, "warn");
    return;
  }
  const ident = normalizeAdhocId(token);
  if (S.catalogById.has(ident)) {
    toast("与 catalog 工具重名：" + ident, "warn");
    return;
  }
  const duplicate = Array.from(S.selection).some((item) =>
    (catalogId(item) ? item : normalizeAdhocId(item)) === ident);
  if (duplicate) {
    toast("已存在相同 id 的选择：" + ident, "warn");
    return;
  }
  S.selection.add(token);
  input.value = "";
  renderTools();
  selectionChanged();
}

// 默认展开有选中项的分组、收起无选中项的分组；搜索或筛选时临时展开。
function collapseUnselectedGroups() {
  S.toolCollapsed = new Set();
  const names = new Set(S.catalog.map((t) => t.group || "其他"));
  names.forEach((name) => {
    const hasSelected = S.catalog.some((t) => (t.group || "其他") === name && S.selection.has(t.id));
    if (!hasSelected) S.toolCollapsed.add(name);
  });
}

function wireEvents() {
  $("search").addEventListener("input", () => {
    renderTools();
  });
  $("preset").addEventListener("change", () => {
    if (isBusy()) return;
    const name = $("preset").value;
    if (!name) return;
    const profile = S.profiles.find((p) => p.name === name);
    if (!profile) return;
    applyProfileSelection(profile);
  });
  $("manage-lists-btn").addEventListener("click", openListModal);
  $("list-modal-close").addEventListener("click", closeListModal);
  $("list-new-btn").addEventListener("click", () => {
    selectListInModal("");
    $("list-name").focus();
  });
  $("list-apply-btn").addEventListener("click", () => {
    if (isBusy()) return;
    const profile = customProfiles(S.profiles).find((p) => p.name === S.listModalName);
    if (!profile) return;
    closeListModal();
    applyProfileSelection(profile);
  });
  $("list-save-btn").addEventListener("click", () => saveListFromModal(false));
  $("list-overwrite-btn").addEventListener("click", () => saveListFromModal(true));
  $("list-delete-btn").addEventListener("click", deleteSelectedListFromModal);
  $("list-modal").addEventListener("click", (ev) => {
    if (ev.target === $("list-modal")) closeListModal();
  });
  $("list-modal").addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") {
      ev.preventDefault();
      closeListModal();
      return;
    }
    if (ev.key !== "Tab") return;
    const focusables = Array.from($("list-modal").querySelectorAll("button, input, summary"))
      .filter((el) => !el.disabled && !el.hidden && el.getClientRects().length > 0);
    if (!focusables.length) return;
    const index = focusables.indexOf(document.activeElement);
    if (ev.shiftKey && index <= 0) {
      ev.preventDefault();
      focusables[focusables.length - 1].focus();
    } else if (!ev.shiftKey && index === focusables.length - 1) {
      ev.preventDefault();
      focusables[0].focus();
    }
  });
  document.querySelectorAll(".filter-chip[data-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      S.toolFilter = btn.getAttribute("data-filter") || "all";
      renderTools();
    });
  });
  $("select-all").addEventListener("click", () => {
    if (isBusy()) return;
    const ids = visibleIds();
    const allOn = ids.length > 0 && ids.every((id) => S.selection.has(id));
    ids.forEach((id) => {
      if (allOn) S.selection.delete(id);
      else S.selection.add(id);
    });
    renderTools();
    selectionChanged();
  });
  $("select-none").addEventListener("click", () => {
    if (isBusy()) return;
    S.selection.clear();
    renderTools();
    selectionChanged();
  });
  $("adhoc-add").addEventListener("click", addAdhoc);
  $("adhoc-input").addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") {
      ev.preventDefault();
      addAdhoc();
    }
  });
  $("keep-going").addEventListener("change", () => {
    $("keep-going-hint").textContent = $("keep-going").checked
      ? "开启时：某项失败后继续执行其余项；关闭后遇错立即停止并回滚。"
      : "关闭时：遇到失败立即停止并回滚本次已修改的文件。";
  });
  $("clear-secrets").addEventListener("change", () => {
    applyClearSecrets($("clear-secrets").checked);
  });
  $("plan-btn").addEventListener("click", () => runPlan());
  $("fetch-versions-btn").addEventListener("click", () => fetchLatestVersions());
  $("sudo-badge").addEventListener("click", () => {
    if (S.running) return;
    renderSudo(true);
  });
  $("log-filter").addEventListener("input", (ev) => {
    S.logFilter = ev.target.value || "";
    applyLogFilter();
  });
  $("run-btn").addEventListener("click", () => {
    const verb = selectedVerb();
    if (verb === "remove") {
      runRemoveWithConfirm(Array.from(S.selection));
      return;
    }
    startRun(verb);
  });
  $("verb").addEventListener("change", () => {
    updateRunButton();
    runPlan();
  });
  $("confirm-cancel").addEventListener("click", closeModal);
  $("confirm-modal").addEventListener("click", (ev) => {
    if (ev.target === $("confirm-modal")) closeModal();
  });
  $("confirm-modal").addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") {
      ev.preventDefault();
      closeModal();
      return;
    }
    if (ev.key !== "Tab") return;
    const focusables = [$("confirm-cancel"), $("confirm-ok")];
    const index = focusables.indexOf(document.activeElement);
    if (ev.shiftKey && index <= 0) {
      ev.preventDefault();
      focusables[focusables.length - 1].focus();
    } else if (!ev.shiftKey && index === focusables.length - 1) {
      ev.preventDefault();
      focusables[0].focus();
    }
  });
  MAIN_TABS.forEach((name) => {
    const button = $(name + "-tab");
    button.addEventListener("click", () => setMainTab(name));
    button.addEventListener("keydown", (ev) => {
      let next = null;
      const index = MAIN_TABS.indexOf(S.mainTab);
      if (ev.key === "ArrowRight") next = (index + 1) % MAIN_TABS.length;
      else if (ev.key === "ArrowLeft") next = (index - 1 + MAIN_TABS.length) % MAIN_TABS.length;
      else if (ev.key === "Home") next = 0;
      else if (ev.key === "End") next = MAIN_TABS.length - 1;
      if (next === null) return;
      ev.preventDefault();
      setMainTab(MAIN_TABS[next]);
      $(MAIN_TABS[next] + "-tab").focus();
    });
  });
  TABS.forEach((name) => {
    const button = $(name + "-tab");
    button.addEventListener("click", () => setTab(name));
    button.addEventListener("keydown", (ev) => {
      let next = null;
      const index = TABS.indexOf(S.tab);
      if (ev.key === "ArrowRight") next = (index + 1) % TABS.length;
      else if (ev.key === "ArrowLeft") next = (index - 1 + TABS.length) % TABS.length;
      else if (ev.key === "Home") next = 0;
      else if (ev.key === "End") next = TABS.length - 1;
      if (next === null) return;
      ev.preventDefault();
      setTab(TABS[next]);
      $(TABS[next] + "-tab").focus();
    });
  });
  $("history-refresh").addEventListener("click", refreshHistory);
  $("log-copy").addEventListener("click", copyLog);
  $("log-download").addEventListener("click", downloadLog);
  $("log").addEventListener("scroll", () => {
    if (!S.running) return;
    const box = $("log");
    const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 8;
    if (!atBottom) $("autoscroll").checked = false;
  });
}

if (typeof document !== "undefined") {
  wireEvents();
  bootstrap();
}

// 纯函数导出，供 Node 内置 test runner 覆盖；浏览器环境无 module。
if (typeof module !== "undefined" && module.exports) {
  module.exports = {
    statusLabel: statusLabel,
    validAdhocToken: validAdhocToken,
    normalizeAdhocId: normalizeAdhocId,
    selectionResultIds: selectionResultIds,
    canLoadHistory: canLoadHistory,
    groupHistoryByDate: groupHistoryByDate,
    groupLabel: groupLabel,
    groupSelectionState: groupSelectionState,
    filterCatalogTools: filterCatalogTools,
    verbLabel: verbLabel,
    historyRunSummary: historyRunSummary,
    filterLogLines: filterLogLines,
    modifiedParamCount: modifiedParamCount,
    isLatestVersion: isLatestVersion,
    customProfiles: customProfiles,
    summarizeTokens: summarizeTokens,
    joinLogLines: joinLogLines,
    appendLogLine: appendLogLine,
    logFileName: logFileName,
  };
}
