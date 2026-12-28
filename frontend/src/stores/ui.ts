import { nextTick } from 'vue'
import { defineStore } from 'pinia'
import { apiFetch, toast } from '@/api/client'
import { useRunStore } from '@/stores/run'
import type { MainTab, RunTab } from '@/types'

const MAIN_TABS: MainTab[] = ['tools', 'runs']
const TABS: RunTab[] = ['results', 'log', 'history']

function setAppInert(inert: boolean) {
  const app = document.getElementById('app') as (HTMLElement & { inert?: boolean }) | null
  if (app) app.inert = inert
}

let confirmAction: (() => Promise<void> | void) | null = null

export const useUiStore = defineStore('ui', {
  state: () => ({
    mainTab: 'tools' as MainTab,
    tab: 'results' as RunTab,
    sudoText: '检查中…',
    sudoClass: 'pill sudo-pill',
    sudoTitle: '点击重新检测 sudo 授权状态',
    sudoHidden: false,
    confirmOpen: false,
    confirmText: '',
    confirmLastFocus: null as HTMLElement | null,
    listOpen: false,
    listLastFocus: null as HTMLElement | null,
  }),
  actions: {
    setMainTab(name: MainTab) {
      if (!MAIN_TABS.includes(name)) return
      this.mainTab = name
    },
    setTab(name: RunTab) {
      if (!TABS.includes(name)) return
      const changed = this.tab !== name
      this.tab = name
      if (changed && name === 'history') useRunStore().refreshHistory()
      if (changed && name === 'log') useRunStore().scrollLogIfAutoscroll()
    },
    mainTabKeydown(ev: KeyboardEvent) {
      let next: number | null = null
      const index = MAIN_TABS.indexOf(this.mainTab)
      if (ev.key === 'ArrowRight') next = (index + 1) % MAIN_TABS.length
      else if (ev.key === 'ArrowLeft') next = (index - 1 + MAIN_TABS.length) % MAIN_TABS.length
      else if (ev.key === 'Home') next = 0
      else if (ev.key === 'End') next = MAIN_TABS.length - 1
      if (next === null) return
      ev.preventDefault()
      this.setMainTab(MAIN_TABS[next])
      document.getElementById(`${MAIN_TABS[next]}-tab`)?.focus()
    },
    tabKeydown(ev: KeyboardEvent) {
      let next: number | null = null
      const index = TABS.indexOf(this.tab)
      if (ev.key === 'ArrowRight') next = (index + 1) % TABS.length
      else if (ev.key === 'ArrowLeft') next = (index - 1 + TABS.length) % TABS.length
      else if (ev.key === 'Home') next = 0
      else if (ev.key === 'End') next = TABS.length - 1
      if (next === null) return
      ev.preventDefault()
      this.setTab(TABS[next])
      document.getElementById(`${TABS[next]}-tab`)?.focus()
    },
    async renderSudo(verbose = false) {
      this.sudoText = '检测中…'
      try {
        const data = await apiFetch<any>('POST', '/api/sudo/check', {})
        // Windows 没有 sudo 预授权概念，徽标整体隐藏
        if (data.platform === 'nt') {
          this.sudoHidden = true
          return
        }
        this.sudoHidden = false
        if (!data.sudo) {
          this.sudoText = '无 sudo 命令'
          this.sudoClass = 'pill sudo-pill warn'
          this.sudoTitle = '系统中未找到 sudo，点击可重新检测'
        } else if (data.available) {
          this.sudoText = 'sudo 已授权'
          this.sudoClass = 'pill sudo-pill ok'
          this.sudoTitle = 'sudo 授权有效，点击可重新检测'
          if (verbose) toast('sudo 授权状态正常', 'ok')
        } else {
          this.sudoText = 'sudo 未授权'
          this.sudoClass = 'pill sudo-pill warn'
          this.sudoTitle = '需要提权前请在终端执行 sudo -v，然后点击此徽标刷新'
          if (verbose) toast('请在终端执行 sudo -v 授权后，再点击此徽标刷新', 'warn')
        }
      } catch (err) {
        this.sudoText = 'sudo 未知'
        this.sudoClass = 'pill sudo-pill warn'
        if (verbose) toast('sudo 状态检测失败', 'error')
      }
    },
    syncInert() {
      setAppInert(this.confirmOpen || this.listOpen)
    },
    openConfirm(text: string, onOk?: () => Promise<void> | void) {
      this.confirmLastFocus = document.activeElement as HTMLElement | null
      this.confirmText = text
      confirmAction = onOk || null
      this.confirmOpen = true
      this.syncInert()
      nextTick(() => document.getElementById('confirm-cancel')?.focus())
    },
    async runConfirmAction() {
      const fn = confirmAction
      confirmAction = null
      if (fn) await fn()
    },
    closeConfirm() {
      this.confirmOpen = false
      this.syncInert()
      if (this.confirmLastFocus && typeof this.confirmLastFocus.focus === 'function') {
        this.confirmLastFocus.focus()
      }
      this.confirmLastFocus = null
    },
    openList() {
      this.listLastFocus = document.activeElement as HTMLElement | null
      this.listOpen = true
      this.syncInert()
    },
    closeList() {
      this.listOpen = false
      this.syncInert()
      if (this.listLastFocus && typeof this.listLastFocus.focus === 'function') {
        this.listLastFocus.focus()
      }
      this.listLastFocus = null
    },
  },
})
