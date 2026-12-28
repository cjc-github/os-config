import { nextTick } from 'vue'
import { defineStore } from 'pinia'
import { apiFetch, toast } from '@/api/client'
import { groupHistoryByDate, joinLogLines, logFileName, selectionResultIds } from '@/utils/format'
import { LogBuffer } from '@/utils/logBuffer'
import type { HistoryRun, PlanData, ResultEntry, Verb } from '@/types'
import { useCatalogStore } from '@/stores/catalog'
import { useUiStore } from '@/stores/ui'

let eventSource: EventSource | null = null
let planTimer: number | null = null
let retries = 0
let logBuffer: LogBuffer | null = null

export const useRunStore = defineStore('run', {
  state: () => ({
    verb: 'install' as Verb,
    running: false,
    starting: false,
    keepGoing: true,
    verifyAfter: true,
    force: false,
    lastPlan: null as PlanData | null,
    planState: 'idle' as 'idle' | 'ok' | 'empty' | 'failed',
    planSeq: 0,
    results: {} as Record<string, ResultEntry>,
    resultPick: [] as string[],
    activeRunId: null as string | null,
    viewedRunId: null as string | null,
    viewingHistory: false,
    rollingBack: false,
    currentItemText: '',
    currentItemVisible: false,
    logStateHidden: true,
    historyRuns: [] as HistoryRun[],
    logFilter: '',
    autoscroll: true,
  }),
  getters: {
    isBusy: (s): boolean => s.running || s.starting,
    runButtonLabel(): string {
      const count = useCatalogStore().selection.length
      const labels: Record<string, string> = { install: '安装', update: '更新', remove: '卸载', verify: '校验', status: '状态' }
      return `${labels[this.verb] || '安装'}所选${count ? ` (${count})` : ''}`
    },
    resultIds(): string[] {
      return selectionResultIds(this.resultPick, Object.keys(this.results))
    },
    resultSummary(): { text: string; count: number; state: string | null } {
      const counts = { ok: 0, skipped: 0, failed: 0, pending: 0 }
      this.resultIds.forEach((id) => {
        const entry = this.results[id] || { install: null, verify: null }
        if (entry.install === 'failed' || entry.verify === 'failed') counts.failed += 1
        else if (entry.install === 'ok' || entry.verify === 'ok') counts.ok += 1
        else if (entry.install === 'skipped' || entry.verify === 'skipped') counts.skipped += 1
        else counts.pending += 1
      })
      const parts = [`成功 ${counts.ok}`]
      if (counts.skipped) parts.push(`跳过 ${counts.skipped}`)
      if (counts.failed) parts.push(`失败 ${counts.failed}`)
      if (counts.pending) parts.push(`未执行 ${counts.pending}`)
      let state: string | null = null
      if (counts.failed) state = 'failed'
      else if (counts.ok && !counts.pending) state = 'ok'
      return { text: parts.join(' · '), count: this.resultIds.length, state }
    },
    historyGroups: (s) => groupHistoryByDate(s.historyRuns),
  },
  actions: {
    attachLogElement(el: HTMLElement | null) {
      if (!el) return
      logBuffer = new LogBuffer(el)
    },
    schedulePlan(delay = 300) {
      if (planTimer !== null) window.clearTimeout(planTimer)
      planTimer = window.setTimeout(() => { this.runPlan() }, delay)
    },
    async runPlan() {
      if (this.isBusy) return
      const catalog = useCatalogStore()
      const pick = catalog.selection.slice()
      if (!pick.length) {
        this.lastPlan = null
        this.planState = 'empty'
        return
      }
      const seq = ++this.planSeq
      try {
        const data = await apiFetch<PlanData>('POST', '/api/plan', { verb: this.verb, pick })
        if (seq !== this.planSeq) return
        this.lastPlan = data
        this.planState = 'ok'
      } catch (err) {
        if (seq === this.planSeq) {
          this.lastPlan = null
          this.planState = 'failed'
        }
      }
    },
    setRunningFlag(running: boolean) {
      this.running = running
      this.logStateHidden = !running
      if (!running) {
        this.currentItemVisible = false
      }
    },
    clearLogState() {
      logBuffer?.clear()
      this.logFilter = ''
    },
    scrollLogIfAutoscroll() {
      if (this.autoscroll) logBuffer?.scrollToBottom()
    },
    setLogFilter(query: string) {
      this.logFilter = query || ''
      logBuffer?.setFilter(this.logFilter)
    },
    onLogScroll(ev: Event) {
      if (!this.running) return
      const box = ev.currentTarget as HTMLElement
      const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 8
      if (!atBottom) this.autoscroll = false
    },
    highlightLog(id: string) {
      this.logFilter = ''
      const match = logBuffer?.highlight(id) || null
      if (match) {
        const ui = useUiStore()
        ui.setMainTab('runs')
        ui.setTab('log')
        nextTick(() => {
          if (typeof match.scrollIntoView === 'function') match.scrollIntoView({ block: 'center' })
        })
      } else {
        toast(`日志中没有找到 [${id}]`)
      }
    },
    handleItem(event: any) {
      const id = event.id
      if (!id) return
      if (event.event === 'item_start') {
        this.currentItemText = `${event.phase === 'verify' ? '校验 ' : '执行 '}${id}`
        this.currentItemVisible = true
        return
      }
      if (event.event !== 'item_end') return
      const phase = event.phase === 'verify' ? 'verify' : 'install'
      const entry = this.results[id] || { install: null, verify: null }
      entry[phase] = event.status || 'failed'
      this.results[id] = entry
    },
    handlePlanEvent(event: any) {
      if (!event || !event.ids) return
      if (!this.lastPlan || this.planState !== 'ok') {
        this.lastPlan = {
          items: (event.ids || []).map((id: string) => ({ id, selected: true, required_by: [], status: 'running' })),
        }
        this.planState = 'ok'
      }
    },
    finishRun(event: any) {
      this.resultIds.forEach((id) => {
        const entry = this.results[id] || { install: null, verify: null }
        if (!entry.install) entry.install = 'not_run'
        if (!entry.verify) entry.verify = 'not_run'
        this.results[id] = entry
      })
      this.setRunningFlag(false)
      const ui = useUiStore()
      ui.setMainTab('runs')
      ui.setTab('results')
      this.schedulePlan(0)
      this.closeEvents()
      toast(event && event.rc === 0 ? '执行完成' : '执行结束，请查看结果', event && event.rc === 0 ? 'ok' : 'warn')
      this.refreshHistory()
      useCatalogStore().refreshInstalled()
    },
    closeEvents() {
      if (eventSource) {
        eventSource.close()
        eventSource = null
      }
    },
    connectEvents(runId?: string | null) {
      this.closeEvents()
      const target = runId || this.activeRunId
      const source = target
        ? new EventSource('/api/events?run_id=' + encodeURIComponent(target))
        : new EventSource('/api/events')
      eventSource = source
      source.addEventListener('open', () => {
        retries = 0
        this.setRunningFlag(true)
      })
      source.addEventListener('log', (ev) => {
        const data = JSON.parse((ev as MessageEvent).data)
        logBuffer?.appendLog(data.line, '', data.id, this.autoscroll)
      })
      source.addEventListener('plan', (ev) => {
        this.handlePlanEvent(JSON.parse((ev as MessageEvent).data))
      })
      source.addEventListener('item', (ev) => {
        this.handleItem(JSON.parse((ev as MessageEvent).data))
      })
      source.addEventListener('rollback', () => {
        this.rollingBack = true
      })
      source.addEventListener('done', (ev) => {
        let data = {}
        try {
          data = JSON.parse((ev as MessageEvent).data)
        } catch (err) {
          data = {}
        }
        this.finishRun(data)
      })
      source.onerror = () => {
        source.close()
        if (eventSource === source) eventSource = null
        if (!this.running || retries >= 5) return
        retries += 1
        const delay = Math.min(30000, 1000 * Math.pow(2, retries))
        window.setTimeout(() => this.connectEvents(this.activeRunId), delay)
      }
    },
    async startRun(verbOverride?: Verb, pickOverride?: string[]) {
      if (this.isBusy) return
      const catalog = useCatalogStore()
      const verb = verbOverride || this.verb
      const pick = pickOverride ? Array.from(pickOverride) : catalog.selection.slice()
      if (!pick.length) {
        toast('请先选择工具', 'warn')
        return
      }
      const body: Record<string, unknown> = {
        verb,
        pick,
        params: catalog.params,
        reset_params: catalog.resetParams.slice(),
        keep_going: this.keepGoing,
        verify_after: this.verifyAfter,
        force: this.force,
      }
      if (verb === 'remove') body.confirm = true
      this.starting = true
      try {
        const data = await apiFetch<{ run_id: string }>('POST', '/api/run', body)
        this.clearLogState()
        this.results = {}
        this.resultPick = pick.slice()
        this.rollingBack = false
        this.viewingHistory = false
        this.currentItemVisible = false
        this.activeRunId = data.run_id
        this.viewedRunId = data.run_id
        this.setRunningFlag(true)
        const ui = useUiStore()
        ui.setMainTab('runs')
        ui.setTab('log')
        this.connectEvents(this.activeRunId)
        toast('已开始执行：' + data.run_id, 'ok')
      } catch (err) {
        // toast 已由 apiFetch 处理
      } finally {
        this.starting = false
      }
    },
    requestRunButton() {
      if (this.verb === 'remove') {
        this.requestRemove(useCatalogStore().selection.slice())
        return
      }
      this.startRun(this.verb)
    },
    requestRemove(pick: string[]) {
      if (!pick.length) {
        toast('请先选择要卸载的工具', 'warn')
        return
      }
      const catalog = useCatalogStore()
      const byId = new Map<string, { id: string; artifacts: string[] }>()
      catalog.installed.forEach((entry) => {
        if (!entry.id) return
        byId.set(entry.id, { id: entry.id, artifacts: entry.artifacts || [] })
      })
      catalog.catalogTools.forEach((tool: any) => {
        if (!tool.id || byId.has(tool.id)) return
        if (tool.type !== 'config' && !(tool.artifacts || []).length) return
        byId.set(tool.id, { id: tool.id, artifacts: tool.artifacts || [] })
      })
      const details = pick.map((id) => {
        const entry = byId.get(id)
        const artifacts = entry && entry.artifacts.length ? `（产物：${entry.artifacts.join('、')}）` : ''
        return id + artifacts
      })
      const text = `将卸载 ${pick.length} 项：${details.join('；')}。该操作会删除已安装包或已写入的配置，确认继续？`
      useUiStore().openConfirm(text, () => this.startRun('remove', pick))
    },
    async confirmModalOk() {
      useUiStore().closeConfirm()
      // openConfirm 回调由 ui store 保管并执行
      await useUiStore().runConfirmAction()
    },
    async refreshHistory() {
      try {
        const runs = await apiFetch<HistoryRun[]>('GET', '/api/history')
        this.historyRuns = Array.isArray(runs) ? runs : []
      } catch (err) {
        // toast 已由 apiFetch 处理
      }
    },
    exitHistoryView() {
      this.viewingHistory = false
      this.viewedRunId = null
      this.resultPick = useCatalogStore().selection.slice()
      this.results = {}
      this.rollingBack = false
      this.clearLogState()
      toast('已退出历史回看')
    },
    async loadHistory(runId: string) {
      if (this.isBusy) {
        toast('执行中无法回看历史', 'warn')
        return
      }
      try {
        const data = await apiFetch<any>('GET', '/api/history/' + encodeURIComponent(runId))
        this.resultPick = data.meta && Array.isArray(data.meta.pick) ? data.meta.pick.slice() : []
        this.results = {}
        this.rollingBack = false
        this.viewedRunId = runId
        this.viewingHistory = true
        ;(data.events || []).forEach((event: any) => {
          if (event.event === 'item_end' && event.id) {
            const entry = this.results[event.id] || { install: null, verify: null }
            entry[event.phase === 'verify' ? 'verify' : 'install'] = event.status || 'failed'
            this.results[event.id] = entry
          }
          if (event.event === 'rollback') this.rollingBack = true
        })
        this.clearLogState()
        logBuffer?.loadPlainLog(data.log || '')
        const ui = useUiStore()
        ui.setMainTab('runs')
        ui.setTab('results')
        toast('已载入历史：' + runId)
      } catch (err) {
        // toast 已由 apiFetch 处理
      }
    },
    async copyLog() {
      try {
        await navigator.clipboard.writeText(joinLogLines(logBuffer?.collectLines() || []))
        toast('日志已复制', 'ok')
      } catch (err) {
        toast('复制失败，请手动选择日志', 'error')
      }
    },
    downloadLog() {
      const blob = new Blob([joinLogLines(logBuffer?.collectLines() || [])], { type: 'text/plain;charset=utf-8' })
      const url = URL.createObjectURL(blob)
      const anchor = document.createElement('a')
      anchor.href = url
      anchor.download = logFileName(this.viewedRunId)
      document.body.appendChild(anchor)
      anchor.click()
      document.body.removeChild(anchor)
      window.setTimeout(() => URL.revokeObjectURL(url), 1000)
    },
  },
})

