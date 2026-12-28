import type { HistoryRun, Profile, ToolFilter, ToolItem } from '@/types'

export const ADHOC_RE = /^(apt|npm|snap):([A-Za-z0-9@][A-Za-z0-9._+/@=:~-]*)$/
export const LOG_ITEM_RE = /^\[(?:INFO|OK|WARN|ERROR|DEBUG)\]\s+\[([A-Za-z0-9][A-Za-z0-9_-]*)\]/

export const GROUP_LABELS: Record<string, string> = {
  core: '基础组件', archive: '压缩归档', transfer: '传输与同步', network: '网络连接',
  netutil: '网络诊断', security: '安全与加密', system: '系统工具', systool: '系统效率',
  config: '环境与配置', development: '编译与构建', devtool: '调试与数据库', runtime: '运行时环境',
  editor: '编辑器', remote: '远程协作', ai: 'AI 编程助手', misc: '其他', '内联包': '内联包',
}

export const VERB_LABELS: Record<string, string> = {
  install: '安装', update: '更新', remove: '卸载', verify: '校验', status: '状态',
}

export function catalogId(token: string): boolean {
  return token.indexOf(':') === -1
}

export function statusLabel(status: string | null | undefined, phase?: string): string {
  const labels: Record<string, string> = {
    ok: '成功', failed: '失败', skipped: '跳过', planned: '待执行', not_run: '未执行', running: '执行中',
  }
  if (phase === 'verify') {
    const verify: Record<string, string> = {
      ok: '通过', failed: '未通过', skipped: '跳过', planned: '待执行', not_run: '未执行', running: '执行中',
    }
    return (status && verify[status]) || status || '未执行'
  }
  return (status && labels[status]) || status || '未执行'
}

export function validAdhocToken(token: unknown): boolean {
  const match = ADHOC_RE.exec(String(token || '').trim())
  return Boolean(match && !match[2].startsWith('-'))
}

export function normalizeAdhocId(token: unknown): string | null {
  const match = ADHOC_RE.exec(String(token || '').trim())
  if (!match || match[2].startsWith('-')) return null
  const ident = match[2].toLowerCase().replace(/[^a-z0-9_-]/g, '-').replace(/^-+|-+$/g, '')
  return ident || null
}

export function selectionResultIds(selection?: string[] | null, toolIds?: string[] | null): string[] {
  const ids: string[] = []
  const seen = new Set<string>()
  const add = (id: string | null | undefined) => {
    if (!id || seen.has(id)) return
    seen.add(id)
    ids.push(id)
  }
  ;(selection || []).forEach((token) => {
    add(catalogId(token) ? token : normalizeAdhocId(token))
  })
  ;(toolIds || []).forEach(add)
  return ids
}

export function canLoadHistory(running: boolean): boolean {
  return !running
}

export function groupLabel(key?: string): string {
  return (key && GROUP_LABELS[key]) || key || '其他'
}

export function groupSelectionState(ids: string[] | null | undefined, selectedSet: Set<string>) {
  const list = Array.isArray(ids) ? ids : []
  let count = 0
  list.forEach((id) => { if (selectedSet.has(id)) count += 1 })
  return {
    total: list.length,
    selected: count,
    checked: list.length > 0 && count === list.length,
    indeterminate: count > 0 && count < list.length,
  }
}

export function filterCatalogTools(
  tools: ToolItem[] | null | undefined,
  opts?: { query?: string; mode?: ToolFilter | string; selected?: Set<string>; installed?: Set<string> },
): ToolItem[] {
  const o = opts || {}
  const query = String(o.query || '').trim().toLowerCase()
  const mode = o.mode || 'all'
  const selected = o.selected || new Set<string>()
  const installed = o.installed || new Set<string>()
  return (Array.isArray(tools) ? tools : []).filter((tool) => {
    if (!tool || !tool.id) return false
    if (mode === 'selected' && !selected.has(tool.id)) return false
    if (mode === 'installed' && !installed.has(tool.id)) return false
    if (!query) return true
    const haystack = `${tool.id} ${tool.desc || ''} ${groupLabel(tool.group)}`.toLowerCase()
    return haystack.indexOf(query) !== -1
  })
}

export function verbLabel(verb?: string): string {
  return (verb && VERB_LABELS[verb]) || verb || '安装'
}

export function historyRunSummary(run?: Partial<HistoryRun> | null) {
  const r = run || {}
  const rc = r.rc === null || r.rc === undefined ? null : Number(r.rc)
  const state = rc === null ? 'warn' : (rc === 0 ? 'ok' : 'fail')
  const badge = rc === null ? '未结束' : (rc === 0 ? '成功' : `失败 rc=${rc}`)
  const stats: string[] = []
  if (Number(r.ok) > 0) stats.push(`成功 ${Number(r.ok)}`)
  if (Number(r.skipped) > 0) stats.push(`跳过 ${Number(r.skipped)}`)
  if (Number(r.failed) > 0) stats.push(`失败 ${Number(r.failed)}`)
  const picks = Array.isArray(r.pick) ? r.pick.filter(Boolean) : []
  const head = picks.slice(0, 4).join('、')
  return {
    state,
    badge,
    verbText: verbLabel(r.verb),
    statsText: stats.join(' · '),
    pickText: picks.length > 4 ? `${head} 等 ${picks.length} 项` : head,
  }
}

export function filterLogLines(lines: string[] | null | undefined, query?: string): string[] {
  const q = String(query || '').trim().toLowerCase()
  const list = Array.isArray(lines) ? lines : []
  if (!q) return list.slice()
  return list.filter((line) => String(line).toLowerCase().indexOf(q) !== -1)
}

export function modifiedParamCount(params?: Record<string, string> | null, resetCount?: number): number {
  return Object.keys(params || {}).length + (Number(resetCount) || 0)
}

interface HistoryEntry {
  run: HistoryRun
  date: string
  time: string
  ts: number
}

function historyEntry(run: HistoryRun): HistoryEntry {
  const item = run || ({} as HistoryRun)
  const raw = String(item.started || '')
  const pad = (n: number) => String(n).padStart(2, '0')
  const parsed = raw ? new Date(raw) : null
  if (parsed && !Number.isNaN(parsed.getTime())) {
    return {
      run: item,
      date: `${parsed.getFullYear()}-${pad(parsed.getMonth() + 1)}-${pad(parsed.getDate())}`,
      time: `${pad(parsed.getHours())}:${pad(parsed.getMinutes())}:${pad(parsed.getSeconds())}`,
      ts: parsed.getTime(),
    }
  }
  const m = String(item.run_id || '').match(/^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})/)
  if (m) {
    return { run: item, date: `${m[1]}-${m[2]}-${m[3]}`, time: `${m[4]}:${m[5]}:${m[6]}`, ts: Number.NaN }
  }
  return { run: item, date: '未知日期', time: '—', ts: Number.NaN }
}

export function groupHistoryByDate(runs?: HistoryRun[] | null): Array<{ date: string; items: HistoryEntry[] }> {
  const groups = new Map<string, HistoryEntry[]>()
  ;(Array.isArray(runs) ? runs : []).forEach((run) => {
    const entry = historyEntry(run)
    if (!groups.has(entry.date)) groups.set(entry.date, [])
    groups.get(entry.date)!.push(entry)
  })
  const keys = Array.from(groups.keys()).sort((a, b) => {
    if (a === '未知日期' || b === '未知日期') return a === b ? 0 : (a === '未知日期' ? 1 : -1)
    return b.localeCompare(a)
  })
  return keys.map((date) => ({
    date,
    items: groups.get(date)!.sort((x, y) => {
      if (!Number.isNaN(x.ts) && !Number.isNaN(y.ts) && x.ts !== y.ts) return y.ts - x.ts
      return String(y.run.started || y.run.run_id || '').localeCompare(String(x.run.started || x.run.run_id || ''))
    }),
  }))
}

export function joinLogLines(lines: string[]): string {
  return lines.join('\n')
}

export function appendLogLine(lines: string[], line: string, limit: number): string[] {
  lines.push(line)
  if (limit > 0 && lines.length > limit) {
    lines.splice(0, lines.length - limit)
  }
  return lines
}

export function logFileName(runId?: string | null): string {
  return `os-config-${runId || 'log'}.log`
}

export function isLatestVersion(value: unknown): boolean {
  return String(value === undefined || value === null ? '' : value).trim().toLowerCase() === 'latest'
}

export function customProfiles(profiles?: Profile[] | null): Profile[] {
  return (Array.isArray(profiles) ? profiles : []).filter((p) => p && p.custom)
}

export function summarizeTokens(tokens?: string[] | null, limit?: number): string {
  const list = Array.isArray(tokens) ? tokens.filter(Boolean) : []
  const max = limit || 12
  if (list.length <= max) return list.join('、')
  return `${list.slice(0, max).join('、')} 等 ${list.length} 项`
}

export function logIdFromLine(line?: string | null): string | null {
  const match = LOG_ITEM_RE.exec(line || '')
  return match ? match[1] : null
}

export function sameToolSet(a?: string[] | null, b?: string[] | null): boolean {
  const left = (Array.isArray(a) ? a : []).slice().sort()
  const right = (Array.isArray(b) ? b : []).slice().sort()
  return left.length === right.length && left.every((v, i) => v === right[i])
}
