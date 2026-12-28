"use strict";

// app.js 是可无 DOM 加载的纯函数集合，便于用 Node 内置 test runner 验证。
const test = require("node:test");
const assert = require("node:assert");

const app = require("../src/os_config/web/static/app.js");

test("statusLabel distinguishes install and verify phases", () => {
  assert.equal(app.statusLabel("ok"), "成功");
  assert.equal(app.statusLabel("failed"), "失败");
  assert.equal(app.statusLabel("ok", "verify"), "通过");
  assert.equal(app.statusLabel("failed", "verify"), "未通过");
  assert.equal(app.statusLabel("not_run", "verify"), "未执行");
  assert.equal(app.statusLabel("skipped", "verify"), "跳过");
});

test("joinLogLines separates log rows with newlines", () => {
  assert.equal(app.joinLogLines(["a", "b", ""]), "a\nb\n");
  assert.equal(app.joinLogLines([]), "");
});

test("isLatestVersion recognizes latest keyword case-insensitively", () => {
  assert.equal(app.isLatestVersion("latest"), true);
  assert.equal(app.isLatestVersion(" Latest "), true);
  assert.equal(app.isLatestVersion("2.1.228"), false);
  assert.equal(app.isLatestVersion(""), false);
});

test("validAdhocToken accepts only apt/npm/snap tokens", () => {
  assert.equal(app.validAdhocToken("apt:jq"), true);
  assert.equal(app.validAdhocToken("npm:@scope/pkg"), true);
  assert.equal(app.validAdhocToken("snap:code"), true);
  assert.equal(app.validAdhocToken("apt:jq;rm -rf /"), false);
  assert.equal(app.validAdhocToken("brew:jq"), false);
  assert.equal(app.validAdhocToken("apt:-x"), false);
  assert.equal(app.validAdhocToken(""), false);
});

test("logFileName uses the viewed run id", () => {
  assert.equal(app.logFileName("20261020-120000-abc123"), "os-config-20261020-120000-abc123.log");
  assert.equal(app.logFileName(null), "os-config-log.log");
  assert.equal(app.logFileName(""), "os-config-log.log");
});

test("normalizeAdhocId mirrors the server id normalization", () => {
  assert.equal(app.normalizeAdhocId("apt:jq"), "jq");
  assert.equal(app.normalizeAdhocId("npm:@scope/pkg"), "scope-pkg");
  assert.equal(app.normalizeAdhocId("snap:code"), "code");
  assert.equal(app.normalizeAdhocId("apt:jq;rm -rf /"), null);
  assert.equal(app.normalizeAdhocId(""), null);
});

test("normalizeAdhocId strips every leading and trailing dash", () => {
  // 与 src/os_config/engine/runtime.py、src/os_config/web/schema.py 的规则一致
  assert.equal(app.normalizeAdhocId("apt:x--"), "x");
  assert.equal(app.normalizeAdhocId("apt:x-"), "x");
  assert.equal(app.normalizeAdhocId("apt:-x"), null);
});

test("selectionResultIds includes adhoc items before item events arrive", () => {
  assert.deepEqual(app.selectionResultIds(["git", "apt:jq"], []), ["git", "jq"]);
  assert.deepEqual(app.selectionResultIds(["apt:foo", "snap:foo"], []), ["foo"]);
  assert.deepEqual(app.selectionResultIds(["git"], ["git", "curl"]), ["git", "curl"]);
  assert.deepEqual(app.selectionResultIds(["apt:jq"], ["jq"]), ["jq"]);
});

test("canLoadHistory blocks playback while a run is active", () => {
  assert.equal(app.canLoadHistory(false), true);
  assert.equal(app.canLoadHistory(true), false);
});

test("groupHistoryByDate groups by local date, sorts dates desc and times desc within a day", () => {
  const runs = [
    { run_id: "a", started: "2026-12-27T09:10:00", verb: "install", rc: 0 },
    { run_id: "b", started: "2026-12-28T08:15:00", verb: "install", rc: 0 },
    { run_id: "c", started: "2026-12-28T18:40:05", verb: "verify", rc: 1 },
    { run_id: "d", started: "2026-12-27T23:59:59", verb: "update", rc: 0 },
  ];
  const groups = app.groupHistoryByDate(runs);
  assert.deepEqual(groups.map((g) => g.date), ["2026-12-28", "2026-12-27"]);
  assert.deepEqual(groups[0].items.map((it) => it.run.run_id), ["c", "b"]);
  assert.deepEqual(groups[0].items.map((it) => it.time), ["18:40:05", "08:15:00"]);
  assert.deepEqual(groups[1].items.map((it) => it.run.run_id), ["d", "a"]);
  assert.deepEqual(app.groupHistoryByDate(null), []);
});

test("groupHistoryByDate falls back to run_id date and puts unknown dates last", () => {
  const groups = app.groupHistoryByDate([
    { run_id: "unknown", started: "" },
    { run_id: "20261225-101112-abcdef", started: "not-a-date" },
  ]);
  assert.deepEqual(groups.map((g) => g.date), ["2026-12-25", "未知日期"]);
  assert.equal(groups[0].items[0].time, "10:11:12");
});

test("groupLabel translates known groups and falls back to raw key", () => {
  assert.equal(app.groupLabel("core"), "基础组件");
  assert.equal(app.groupLabel("ai"), "AI 编程助手");
  assert.equal(app.groupLabel("custom-group"), "custom-group");
  assert.equal(app.groupLabel(""), "其他");
});

test("groupSelectionState reports tri-state checkbox flags", () => {
  assert.deepEqual(app.groupSelectionState(["a", "b"], new Set(["a", "b"])), {
    total: 2, selected: 2, checked: true, indeterminate: false,
  });
  assert.deepEqual(app.groupSelectionState(["a", "b"], new Set(["a"])), {
    total: 2, selected: 1, checked: false, indeterminate: true,
  });
  assert.equal(app.groupSelectionState([], new Set()).checked, false);
});

test("filterCatalogTools filters by mode and searches Chinese group labels", () => {
  const tools = [
    { id: "git-cli", group: "config", desc: "Git" },
    { id: "claude", group: "ai", desc: "Claude Code" },
    { id: "zip", group: "archive", desc: "压缩" },
  ];
  const opts = { selected: new Set(["zip"]), installed: new Set(["claude"]) };
  assert.deepEqual(app.filterCatalogTools(tools, { ...opts, mode: "selected" }).map((t) => t.id), ["zip"]);
  assert.deepEqual(app.filterCatalogTools(tools, { ...opts, mode: "installed" }).map((t) => t.id), ["claude"]);
  assert.deepEqual(app.filterCatalogTools(tools, { ...opts, query: "AI 编程" }).map((t) => t.id), ["claude"]);
  assert.deepEqual(app.filterCatalogTools(tools, { ...opts, query: "GIT-CLI" }).map((t) => t.id), ["git-cli"]);
});

test("historyRunSummary formats status badge, stats and truncated pick list", () => {
  const ok = app.historyRunSummary({ rc: 0, verb: "install", ok: 3, skipped: 1, failed: 0, pick: ["a", "b", "c", "d", "e"] });
  assert.equal(ok.state, "ok");
  assert.equal(ok.badge, "成功");
  assert.equal(ok.verbText, "安装");
  assert.equal(ok.statsText, "成功 3 · 跳过 1");
  assert.equal(ok.pickText, "a、b、c、d 等 5 项");
  const bad = app.historyRunSummary({ rc: 2, verb: "remove", ok: 0, skipped: 0, failed: 2, pick: ["x"] });
  assert.equal(bad.state, "fail");
  assert.equal(bad.badge, "失败 rc=2");
  assert.equal(bad.verbText, "卸载");
  assert.equal(bad.statsText, "失败 2");
});

test("filterLogLines matches case-insensitively and returns copy when empty", () => {
  const lines = ["[INFO] [git] Cloning", "[ERROR] [curl] Timeout", "plain line"];
  assert.deepEqual(app.filterLogLines(lines, "ERROR"), ["[ERROR] [curl] Timeout"]);
  assert.deepEqual(app.filterLogLines(lines, "  "), lines);
  assert.notEqual(app.filterLogLines(lines, ""), lines);
});

test("modifiedParamCount adds changed keys and reset markers", () => {
  assert.equal(app.modifiedParamCount({ A: "1", B: "2" }, 3), 5);
  assert.equal(app.modifiedParamCount(null, undefined), 0);
});

test("appendLogLine keeps raw stream order and drops the oldest line", () => {
  const lines = [];
  app.appendLogLine(lines, "git a", 4);
  app.appendLogLine(lines, "jq a", 4);
  app.appendLogLine(lines, "git b", 4);
  app.appendLogLine(lines, "jq b", 4);
  assert.deepEqual(lines, ["git a", "jq a", "git b", "jq b"]);
  app.appendLogLine(lines, "git c", 4);
  assert.deepEqual(lines, ["jq a", "git b", "jq b", "git c"]);
});


test("customProfiles returns only custom lists and tolerates bad input", () => {
  const profiles = [{ name: "default", tools: ["git"] }, { name: "mine", custom: true, tools: ["git"] }];
  assert.deepEqual(app.customProfiles(profiles), [profiles[1]]);
  assert.deepEqual(app.customProfiles(null), []);
});

test("summarizeTokens truncates long tool lists with total count", () => {
  assert.equal(app.summarizeTokens(["git", "curl"], 12), "git、curl");
  assert.equal(app.summarizeTokens(["a", "b", "c"], 2), "a、b 等 3 项");
  assert.equal(app.summarizeTokens([], 12), "");
});
