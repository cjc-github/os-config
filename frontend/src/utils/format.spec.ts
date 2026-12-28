import { test, expect } from 'vitest'
import * as f from './format'
import type { HistoryRun, ToolItem } from '@/types'

test('statusLabel distinguishes install and verify phases', () => {
  expect(f.statusLabel('ok')).toBe('成功')
  expect(f.statusLabel('failed')).toBe('失败')
  expect(f.statusLabel('ok', 'verify')).toBe('通过')
  expect(f.statusLabel('failed', 'verify')).toBe('未通过')
  expect(f.statusLabel('not_run', 'verify')).toBe('未执行')
  expect(f.statusLabel('skipped', 'verify')).toBe('跳过')
})

test('joinLogLines separates log rows with newlines', () => {
  expect(f.joinLogLines(['a', 'b', ''])).toBe('a\nb\n')
  expect(f.joinLogLines([])).toBe('')
})

test('isLatestVersion recognizes latest keyword case-insensitively', () => {
  expect(f.isLatestVersion('latest')).toBe(true)
  expect(f.isLatestVersion(' Latest ')).toBe(true)
  expect(f.isLatestVersion('2.1.228')).toBe(false)
  expect(f.isLatestVersion('')).toBe(false)
})

test('validAdhocToken accepts only apt/npm/snap tokens', () => {
  expect(f.validAdhocToken('apt:jq')).toBe(true)
  expect(f.validAdhocToken('npm:@scope/pkg')).toBe(true)
  expect(f.validAdhocToken('snap:code')).toBe(true)
  expect(f.validAdhocToken('apt:jq;rm -rf /')).toBe(false)
  expect(f.validAdhocToken('brew:jq')).toBe(false)
  expect(f.validAdhocToken('apt:-x')).toBe(false)
  expect(f.validAdhocToken('')).toBe(false)
})

test('logFileName uses the viewed run id', () => {
  expect(f.logFileName('20261020-120000-abc123')).toBe('os-config-20261020-120000-abc123.log')
  expect(f.logFileName(null)).toBe('os-config-log.log')
  expect(f.logFileName('')).toBe('os-config-log.log')
})

test('normalizeAdhocId mirrors the server id normalization', () => {
  expect(f.normalizeAdhocId('apt:jq')).toBe('jq')
  expect(f.normalizeAdhocId('npm:@scope/pkg')).toBe('scope-pkg')
  expect(f.normalizeAdhocId('snap:code')).toBe('code')
  expect(f.normalizeAdhocId('apt:jq;rm -rf /')).toBe(null)
  expect(f.normalizeAdhocId('')).toBe(null)
})

test('normalizeAdhocId strips every leading and trailing dash', () => {
  expect(f.normalizeAdhocId('apt:x--')).toBe('x')
  expect(f.normalizeAdhocId('apt:x-')).toBe('x')
  expect(f.normalizeAdhocId('apt:-x')).toBe(null)
})

test('selectionResultIds includes adhoc items before item events arrive', () => {
  expect(f.selectionResultIds(['git', 'apt:jq'], [])).toEqual(['git', 'jq'])
  expect(f.selectionResultIds(['apt:foo', 'snap:foo'], [])).toEqual(['foo'])
  expect(f.selectionResultIds(['git'], ['git', 'curl'])).toEqual(['git', 'curl'])
  expect(f.selectionResultIds(['apt:jq'], ['jq'])).toEqual(['jq'])
})

test('canLoadHistory blocks playback while a run is active', () => {
  expect(f.canLoadHistory(false)).toBe(true)
  expect(f.canLoadHistory(true)).toBe(false)
})

test('groupHistoryByDate groups by local date, sorts dates desc and times desc within a day', () => {
  const runs = [
    { run_id: 'a', started: '2026-12-27T09:10:00', verb: 'install', rc: 0 },
    { run_id: 'b', started: '2026-12-28T08:15:00', verb: 'install', rc: 0 },
    { run_id: 'c', started: '2026-12-28T18:40:05', verb: 'verify', rc: 1 },
    { run_id: 'd', started: '2026-12-27T23:59:59', verb: 'update', rc: 0 },
  ]
  const groups = f.groupHistoryByDate(runs)
  expect(groups.map((g) => g.date)).toEqual(['2026-12-28', '2026-12-27'])
  expect(groups[0].items.map((it) => it.run.run_id)).toEqual(['c', 'b'])
  expect(groups[0].items.map((it) => it.time)).toEqual(['18:40:05', '08:15:00'])
  expect(groups[1].items.map((it) => it.run.run_id)).toEqual(['d', 'a'])
  expect(f.groupHistoryByDate(null)).toEqual([])
})

test('groupHistoryByDate falls back to run_id date and puts unknown dates last', () => {
  const groups = f.groupHistoryByDate([
    { run_id: 'unknown', started: '' },
    { run_id: '20261225-101112-abcdef', started: 'not-a-date' },
  ] as HistoryRun[])
  expect(groups.map((g) => g.date)).toEqual(['2026-12-25', '未知日期'])
  expect(groups[0].items[0].time).toBe('10:11:12')
})

test('groupLabel translates known groups and falls back to raw key', () => {
  expect(f.groupLabel('core')).toBe('基础组件')
  expect(f.groupLabel('ai')).toBe('AI 编程助手')
  expect(f.groupLabel('custom-group')).toBe('custom-group')
  expect(f.groupLabel('')).toBe('其他')
})

test('groupSelectionState reports tri-state checkbox flags', () => {
  expect(f.groupSelectionState(['a', 'b'], new Set(['a', 'b']))).toEqual({
    total: 2, selected: 2, checked: true, indeterminate: false,
  })
  expect(f.groupSelectionState(['a', 'b'], new Set(['a']))).toEqual({
    total: 2, selected: 1, checked: false, indeterminate: true,
  })
  expect(f.groupSelectionState([], new Set()).checked).toBe(false)
})

test('filterCatalogTools filters by mode and searches Chinese group labels', () => {
  const tools: ToolItem[] = [
    { id: 'git-cli', group: 'config', desc: 'Git' },
    { id: 'claude', group: 'ai', desc: 'Claude Code' },
    { id: 'zip', group: 'archive', desc: '压缩' },
  ]
  const opts = { selected: new Set(['zip']), installed: new Set(['claude']) }
  expect(f.filterCatalogTools(tools, { ...opts, mode: 'selected' }).map((t) => t.id)).toEqual(['zip'])
  expect(f.filterCatalogTools(tools, { ...opts, mode: 'installed' }).map((t) => t.id)).toEqual(['claude'])
  expect(f.filterCatalogTools(tools, { ...opts, query: 'AI 编程' }).map((t) => t.id)).toEqual(['claude'])
  expect(f.filterCatalogTools(tools, { ...opts, query: 'GIT-CLI' }).map((t) => t.id)).toEqual(['git-cli'])
})

test('historyRunSummary formats status badge, stats and truncated pick list', () => {
  const ok = f.historyRunSummary({ rc: 0, verb: 'install', ok: 3, skipped: 1, failed: 0, pick: ['a', 'b', 'c', 'd', 'e'] })
  expect(ok.state).toBe('ok')
  expect(ok.badge).toBe('成功')
  expect(ok.verbText).toBe('安装')
  expect(ok.statsText).toBe('成功 3 · 跳过 1')
  expect(ok.pickText).toBe('a、b、c、d 等 5 项')
  const bad = f.historyRunSummary({ rc: 2, verb: 'remove', ok: 0, skipped: 0, failed: 2, pick: ['x'] })
  expect(bad.state).toBe('fail')
  expect(bad.badge).toBe('失败 rc=2')
  expect(bad.verbText).toBe('卸载')
  expect(bad.statsText).toBe('失败 2')
})

test('filterLogLines matches case-insensitively and returns copy when empty', () => {
  const lines = ['[INFO] [git] Cloning', '[ERROR] [curl] Timeout', 'plain line']
  expect(f.filterLogLines(lines, 'ERROR')).toEqual(['[ERROR] [curl] Timeout'])
  expect(f.filterLogLines(lines, '  ')).toEqual(lines)
  expect(f.filterLogLines(lines, '')).not.toBe(lines)
})

test('modifiedParamCount adds changed keys and reset markers', () => {
  expect(f.modifiedParamCount({ A: '1', B: '2' }, 3)).toBe(5)
  expect(f.modifiedParamCount(null, undefined)).toBe(0)
})

test('appendLogLine keeps raw stream order and drops the oldest line', () => {
  const lines: string[] = []
  f.appendLogLine(lines, 'git a', 4)
  f.appendLogLine(lines, 'jq a', 4)
  f.appendLogLine(lines, 'git b', 4)
  f.appendLogLine(lines, 'jq b', 4)
  expect(lines).toEqual(['git a', 'jq a', 'git b', 'jq b'])
  f.appendLogLine(lines, 'git c', 4)
  expect(lines).toEqual(['jq a', 'git b', 'jq b', 'git c'])
})

test('customProfiles returns only custom lists and tolerates bad input', () => {
  const profiles = [{ name: 'default', tools: ['git'] }, { name: 'mine', custom: true, tools: ['git'] }]
  expect(f.customProfiles(profiles)).toEqual([profiles[1]])
  expect(f.customProfiles(null)).toEqual([])
})

test('summarizeTokens truncates long tool lists with total count', () => {
  expect(f.summarizeTokens(['git', 'curl'], 12)).toBe('git、curl')
  expect(f.summarizeTokens(['a', 'b', 'c'], 2)).toBe('a、b 等 3 项')
  expect(f.summarizeTokens([], 12)).toBe('')
})
