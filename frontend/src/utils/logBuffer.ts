// 高频日志采用受控命令式缓冲写入 DOM，避免每条 SSE 日志触发整棵虚拟树重排；
// 文本一律通过 textContent 写入，杜绝 XSS。
import { appendLogLine, filterLogLines, logIdFromLine } from '@/utils/format'

const MAX_LOG_LINES = 5000

interface LogGroupNodes {
  section: HTMLDetailsElement
  body: HTMLDivElement
  count: HTMLSpanElement
  lines: number
}

export class LogBuffer {
  private root: HTMLElement
  private groups = new Map<string, LogGroupNodes>()
  private logLines: string[] = []
  private lineTotal = 0
  private filter = ''

  constructor(root: HTMLElement) {
    this.root = root
  }

  clear() {
    while (this.root.firstChild) this.root.removeChild(this.root.firstChild)
    this.groups.clear()
    this.lineTotal = 0
    this.logLines = []
    this.filter = ''
  }

  scrollToBottom() {
    this.root.scrollTop = this.root.scrollHeight
    this.groups.forEach((g) => { g.body.scrollTop = g.body.scrollHeight })
  }

  scrollToTop() {
    this.root.scrollTop = 0
  }

  setFilter(query: string) {
    this.filter = query || ''
    this.applyFilter()
  }

  applyFilter() {
    const q = this.filter.trim().toLowerCase()
    this.groups.forEach((group) => {
      let visible = 0
      Array.from(group.body.querySelectorAll<HTMLElement>('.log-line')).forEach((line) => {
        const hit = !q || (line.textContent || '').toLowerCase().indexOf(q) !== -1
        line.hidden = !hit
        if (hit) visible += 1
      })
      group.section.hidden = q !== '' && visible === 0
      if (q) group.section.open = true
      group.count.textContent = q ? `${visible}/${group.lines}` : String(group.lines)
    })
  }

  private logGroup(toolId?: string | null): LogGroupNodes {
    const key = toolId || ''
    const existing = this.groups.get(key)
    if (existing) return existing
    const section = document.createElement('details')
    section.className = 'log-group'
    section.open = true
    if (toolId) section.setAttribute('data-tool', toolId)
    const title = document.createElement('summary')
    title.className = 'log-group-title'
    const name = document.createElement('span')
    name.className = 'log-group-name'
    name.textContent = toolId || '未归属'
    const count = document.createElement('span')
    count.className = 'log-group-count'
    count.textContent = '0'
    title.appendChild(name)
    title.appendChild(count)
    const body = document.createElement('div')
    body.className = 'log-group-body'
    section.appendChild(title)
    section.appendChild(body)
    this.root.appendChild(section)
    const group = { section, body, count, lines: 0 }
    this.groups.set(key, group)
    return group
  }

  appendLog(line: string, cls = '', toolId?: string | null, autoscroll = true) {
    appendLogLine(this.logLines, line, MAX_LOG_LINES)
    const group = this.logGroup(toolId)
    const row = document.createElement('span')
    row.textContent = line
    row.className = 'log-line' + (cls ? ` ${cls}` : '')
    group.body.appendChild(row)
    group.lines += 1
    this.lineTotal += 1
    group.count.textContent = String(group.lines)
    if (autoscroll) this.scrollToBottom()
    this.trimLog()
    if (this.filter.trim()) this.applyFilter()
  }

  loadPlainLog(text: string) {
    this.clear()
    ;(text || '').split('\n').forEach((line) => {
      if (line) this.appendLog(line, '', logIdFromLine(line), false)
    })
    this.scrollToTop()
  }

  private trimLog() {
    while (this.lineTotal > MAX_LOG_LINES) {
      const section = this.root.querySelector('.log-group') as HTMLDetailsElement | null
      if (!section) break
      const line = section.querySelector('.log-line')
      if (!line) {
        section.remove()
        continue
      }
      const key = section.getAttribute('data-tool') || ''
      const group = this.groups.get(key)
      line.remove()
      this.lineTotal -= 1
      if (group) {
        group.lines -= 1
        group.count.textContent = String(group.lines)
        if (!group.lines) {
          group.section.remove()
          this.groups.delete(key)
        }
      }
    }
  }

  collectLines(): string[] {
    return filterLogLines(this.logLines, this.filter)
  }

  // 返回高亮匹配的首个元素（供滚动定位）；无匹配返回 null
  highlight(id: string): HTMLElement | null {
    if (this.filter) {
      this.filter = ''
      this.applyFilter()
    }
    const group = this.groups.get(id)
    const needle = `[${id}]`
    const lines = Array.from(this.root.querySelectorAll<HTMLElement>('.log-line'))
    lines.forEach((line) => line.classList.remove('highlight'))
    const matches = lines.filter((line) => {
      if (group && group.body.contains(line)) return true
      return (line.textContent || '').indexOf(needle) !== -1
    })
    matches.forEach((line) => {
      line.classList.add('highlight')
      const owner = line.closest('details')
      if (owner) owner.open = true
    })
    return matches[0] || null
  }
}
