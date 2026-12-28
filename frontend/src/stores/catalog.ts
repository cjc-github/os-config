import { defineStore } from 'pinia'
import { apiFetch, toast } from '@/api/client'
import {
  catalogId,
  filterCatalogTools,
  isLatestVersion,
  modifiedParamCount,
  normalizeAdhocId,
  sameToolSet,
  summarizeTokens,
  validAdhocToken,
} from '@/utils/format'
import type {
  InstalledEntry,
  LatestVersionInfo,
  ParamField,
  ParamGroup,
  Profile,
  ToolFilter,
  ToolItem,
} from '@/types'
import { useRunStore } from '@/stores/run'

export const useCatalogStore = defineStore('catalog', {
  state: () => ({
    catalog: [] as ToolItem[],
    profiles: [] as Profile[],
    paramGroups: [] as ParamGroup[],
    selection: [] as string[],
    installed: [] as InstalledEntry[],
    catalogTools: [] as ToolItem[],
    params: {} as Record<string, string>,
    resetParams: [] as string[],
    originalParams: {} as Record<string, string>,
    defaults: {} as Record<string, string>,
    secrets: {} as Record<string, string>,
    clearSecretsApplied: [] as string[],
    clearSecretsChecked: false,
    latestVersions: {} as Record<string, LatestVersionInfo>,
    latestFetching: false,
    collapsedGroups: [] as string[],
    toolCollapsed: [] as string[],
    toolFilter: 'all' as ToolFilter,
    search: '',
    preset: '',
    adhocInput: '',
  }),
  getters: {
    selectedSet: (s): Set<string> => new Set(s.selection),
    installedIds: (s): Set<string> => new Set(s.installed.map((e) => e.id).filter(Boolean)),
    selectedCatalogIds(): Set<string> {
      const ids = new Set<string>()
      this.selection.forEach((token) => { if (catalogId(token)) ids.add(token) })
      return ids
    },
    catalogById: (s): Map<string, ToolItem> => new Map(s.catalog.map((t) => [t.id, t])),
    filteredTools(s): ToolItem[] {
      return filterCatalogTools(s.catalog, {
        query: s.search,
        mode: s.toolFilter,
        selected: new Set(s.selection),
        installed: new Set(s.installed.map((e) => e.id).filter(Boolean)),
      })
    },
    visibleIds(): string[] {
      return this.filteredTools.map((t) => t.id)
    },
    allVisibleSelected(): boolean {
      return this.visibleIds.length > 0 && this.visibleIds.every((id) => this.selectedSet.has(id))
    },
    adhocTokens(s): string[] {
      const query = (s.search || '').trim().toLowerCase()
      return s.selection.filter((token) => !catalogId(token) && (!query || token.toLowerCase().includes(query)))
    },
    visibleGroups(s): ParamGroup[] {
      const ids = new Set(s.selection.filter((t) => catalogId(t)))
      return s.paramGroups.filter((group) => (group.tools || []).some((t) => ids.has(t)))
    },
    hasSecretField(): boolean {
      return this.visibleGroups.some((g) => (g.fields || []).some((f) => f.secret))
    },
    paramCount(s): number {
      return modifiedParamCount(s.params, s.resetParams.length)
    },
    showFetchVersions(): boolean {
      return this.visibleGroups.some((g) => (g.fields || []).some((f) => f.allow_latest))
    },
    customLists(s): Profile[] {
      return s.profiles.filter((p) => p && p.custom)
    },
    builtinProfiles(s): Profile[] {
      return s.profiles.filter((p) => !p.custom)
    },
    customListOptions(s): Profile[] {
      return s.profiles.filter((p) => p.custom)
    },
  },
  actions: {
    isBusy(): boolean {
      const run = useRunStore()
      return run.running || run.starting
    },
    defaultProfileTools(): string[] {
      const profile = this.profiles.find((p) => p.name === 'default')
      return profile && Array.isArray(profile.tools) ? profile.tools.slice() : []
    },
    applyBootstrap(cat: any, st: any) {
      this.catalog = cat.catalog || []
      this.profiles = cat.profiles || st.profiles || []
      this.paramGroups = cat.param_groups || []
      this.secrets = st.secrets || {}
      this.originalParams = Object.assign({}, st.params || {})
      this.defaults = st.defaults || {}
      const selection = st.selection || {}
      const tools = Array.isArray(selection.tools) ? selection.tools : this.defaultProfileTools()
      this.selection = Array.from(new Set<string>([].concat(tools, selection.adhoc || [])))
      this.collapseUnselectedGroups()
      const run = useRunStore()
      if (selection.verb && ['install', 'update', 'remove', 'verify', 'status'].includes(selection.verb)) {
        run.verb = selection.verb
      }
      this.resultPickSync()
      const matched = this.profiles.find((p) => sameToolSet(p.tools || [], this.selection))
      this.preset = matched ? matched.name : ''
    },
    resultPickSync() {
      useRunStore().resultPick = this.selection.slice()
    },
    isToolGroupOpen(groupName: string): boolean {
      const query = (this.search || '').trim().toLowerCase()
      if (query || this.toolFilter !== 'all') return true
      return !this.toolCollapsed.includes(groupName)
    },
    toggleGroupOpen(groupName: string) {
      if (this.isToolGroupOpen(groupName)) {
        if (!this.toolCollapsed.includes(groupName)) this.toolCollapsed.push(groupName)
      } else {
        this.toolCollapsed = this.toolCollapsed.filter((g) => g !== groupName)
      }
    },
    toggleTool(id: string, checked: boolean) {
      if (this.isBusy()) return
      if (checked) {
        if (!this.selection.includes(id)) this.selection.push(id)
      } else {
        this.selection = this.selection.filter((item) => item !== id)
      }
      this.selectionChanged()
    },
    toggleGroup(ids: string[], checked: boolean) {
      if (this.isBusy()) return
      const next = new Set(this.selection)
      ids.forEach((id) => { if (checked) next.add(id); else next.delete(id) })
      this.selection = Array.from(next)
      this.selectionChanged()
    },
    selectionChanged(resetPreset = true) {
      if (resetPreset) this.preset = ''
      useRunStore().schedulePlan(300)
    },
    selectAllVisible() {
      if (this.isBusy()) return
      const ids = this.visibleIds
      const allOn = ids.length > 0 && ids.every((id) => this.selectedSet.has(id))
      const next = new Set(this.selection)
      ids.forEach((id) => { if (allOn) next.delete(id); else next.add(id) })
      this.selection = Array.from(next)
      this.selectionChanged()
    },
    clearSelection() {
      if (this.isBusy()) return
      this.selection = []
      this.selectionChanged()
    },
    applyProfileSelection(profile: Profile) {
      if (!profile || this.isBusy()) return
      const tools = Array.isArray(profile.tools) ? profile.tools : []
      const catalogMap = this.catalogById
      const usable = tools.filter((t) => typeof t === 'string' && (t.indexOf(':') !== -1 || catalogMap.has(t)))
      this.selection = Array.from(new Set(usable))
      if (usable.length !== tools.length) toast('清单中部分工具已不在当前 catalog，已跳过', 'warn')
      this.collapseUnselectedGroups()
      this.preset = profile.name
      this.selectionChanged(false)
    },
    onPresetChange(name: string) {
      this.preset = name
      if (this.isBusy() || !name) return
      const profile = this.profiles.find((p) => p.name === name)
      if (profile) this.applyProfileSelection(profile)
    },
    collapseUnselectedGroups() {
      const collapsed: string[] = []
      const names = Array.from(new Set(this.catalog.map((t) => t.group || '其他')))
      const selected = this.selectedSet
      names.forEach((name) => {
        const hasSelected = this.catalog.some((t) => (t.group || '其他') === name && selected.has(t.id))
        if (!hasSelected) collapsed.push(name)
      })
      this.toolCollapsed = collapsed
    },
    addAdhoc() {
      if (this.isBusy()) return
      const token = (this.adhocInput || '').trim()
      if (!validAdhocToken(token)) {
        toast('格式应为 apt:/npm:/snap: 加包名，例如 apt:jq', 'warn')
        return
      }
      if (this.selectedSet.has(token)) {
        toast('已在清单中：' + token, 'warn')
        return
      }
      const ident = normalizeAdhocId(token)
      if (this.catalogById.has(ident || '')) {
        toast('与 catalog 工具重名：' + ident, 'warn')
        return
      }
      const duplicate = this.selection.some((item) => (catalogId(item) ? item : normalizeAdhocId(item)) === ident)
      if (duplicate) {
        toast('已存在相同 id 的选择：' + ident, 'warn')
        return
      }
      this.selection = [...this.selection, token]
      this.adhocInput = ''
      this.selectionChanged()
    },
    defaultValue(field: ParamField): string {
      // 使用 `in` 触发 Proxy has 陷阱，保证 computed 内依赖收集生效
      return field.key in this.defaults ? this.defaults[field.key] : ''
    },
    currentValue(field: ParamField): string {
      if (field.key in this.params) return this.params[field.key]
      if (field.secret) return ''
      return field.key in this.originalParams ? this.originalParams[field.key] : ''
    },
    secretPlaceholder(field: ParamField): string {
      if (this.clearSecretsApplied.includes(field.key) && this.secrets[field.key]) return '将清除已保存的口令'
      if (Object.prototype.hasOwnProperty.call(this.secrets, field.key) && this.secrets[field.key]) {
        return '已设置（输入新值以覆盖）'
      }
      return field.placeholder || ''
    },
    commitParam(field: ParamField, value: string) {
      this.resetParams = this.resetParams.filter((k) => k !== field.key)
      if (field.secret && value === '') {
        delete this.params[field.key]
      } else if (!field.secret && value === this.defaultValue(field)) {
        delete this.params[field.key]
      } else {
        this.params[field.key] = value
      }
    },
    resetParam(field: ParamField) {
      delete this.params[field.key]
      if (!this.resetParams.includes(field.key)) this.resetParams.push(field.key)
    },
    applyClearSecrets(enabled: boolean) {
      const keys: string[] = []
      this.paramGroups.forEach((group) => {
        (group.fields || []).forEach((field) => { if (field.secret) keys.push(field.key) })
      })
      if (enabled) {
        keys.forEach((key) => {
          if (!Object.prototype.hasOwnProperty.call(this.params, key)) {
            this.params[key] = ''
            if (!this.clearSecretsApplied.includes(key)) this.clearSecretsApplied.push(key)
          }
        })
      } else {
        keys.forEach((key) => {
          if (this.clearSecretsApplied.includes(key) && this.params[key] === '') delete this.params[key]
        })
        this.clearSecretsApplied = []
      }
    },
    isLatest(value: unknown): boolean {
      return isLatestVersion(value)
    },
    async fetchLatestVersions() {
      if (this.latestFetching) return
      this.latestFetching = true
      try {
        const data: { items?: LatestVersionInfo[] } = await apiFetch('POST', '/api/versions/latest', { params: this.params, force: true })
        ;(data.items || []).forEach((item) => {
          if (item && item.key) this.latestVersions[item.key] = item
        })
      } catch (err) {
        // 接口错误已由 apiFetch 提示
      } finally {
        this.latestFetching = false
      }
    },
    async refreshInstalled() {
      try {
        const data = await apiFetch<any>('GET', '/api/installed')
        this.installed = data.entries || []
        this.catalogTools = data.catalog_tools || []
      } catch (err) {
        this.installed = []
        this.catalogTools = []
      }
    },
    async refreshProfiles(preferredPreset?: string) {
      const keep = preferredPreset !== undefined ? preferredPreset : this.preset
      const cat = await apiFetch<any>('GET', '/api/catalog')
      if (cat.catalog) this.catalog = cat.catalog
      if (cat.param_groups) this.paramGroups = cat.param_groups
      this.profiles = cat.profiles || []
      this.preset = keep && this.profiles.some((p) => p.name === keep) ? keep : ''
    },
    listSummaryText(): string {
      const picked = this.selection
      return `已选 ${picked.length} 项` + (picked.length ? `：${summarizeTokens(picked, 12)}` : '')
    },
  },
})
