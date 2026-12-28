<script setup lang="ts">
import { onBeforeUnmount, onMounted } from 'vue'
import { apiFetch, setBootstrapToken, stripTokenFromUrl } from '@/api/client'
import { useCatalogStore } from '@/stores/catalog'
import { useRunStore } from '@/stores/run'
import { useUiStore } from '@/stores/ui'
import TopBar from '@/components/TopBar.vue'
import ToolListPanel from '@/components/ToolListPanel.vue'
import ParamsPanel from '@/components/ParamsPanel.vue'
import RunPanel from '@/components/RunPanel.vue'
import ConfirmModal from '@/components/ConfirmModal.vue'
import ListModal from '@/components/ListModal.vue'
import ToastHost from '@/components/ToastHost.vue'

const catalog = useCatalogStore()
const run = useRunStore()
const ui = useUiStore()

const MAIN_TABS = [
  { key: 'tools', label: '工具与参数' },
  { key: 'runs', label: '运行详情' },
] as const

async function bootstrap() {
  const url = new URL(window.location.href)
  const token = url.searchParams.get('token') || ''
  if (token) setBootstrapToken(token)
  try {
    // 首次请求同时走 query token（后端中间件下发 HttpOnly Cookie）与 X-UI-Token 头
    const st = await apiFetch<any>('GET', token ? `/api/state?token=${encodeURIComponent(token)}` : '/api/state')
    stripTokenFromUrl()
    setBootstrapToken('')
    const cat = await apiFetch<any>('GET', '/api/catalog')
    catalog.applyBootstrap(cat, st)
    run.resultPick = catalog.selection.slice()
    run.setRunningFlag(Boolean(st.running))
    ui.renderSudo()
    catalog.refreshInstalled()
    run.refreshHistory()
    run.schedulePlan(0)
    if (st.running) {
      run.viewedRunId = (st.current && st.current.run_id) || null
      ui.setMainTab('runs')
      ui.setTab('log')
      run.connectEvents(st.current && st.current.run_id)
    }
  } catch (err) {
    stripTokenFromUrl()
    setBootstrapToken('')
    run.setRunningFlag(false)
  }
}

onMounted(() => {
  bootstrap()
})

onBeforeUnmount(() => {
  run.closeEvents()
})
</script>

<template>
  <TopBar />

  <nav class="maintabs" role="tablist" aria-label="功能区">
    <button
      v-for="t in MAIN_TABS"
      :id="t.key + '-tab'"
      :key="t.key"
      class="maintab"
      :class="{ 'is-active': ui.mainTab === t.key }"
      type="button"
      role="tab"
      :aria-selected="ui.mainTab === t.key ? 'true' : 'false'"
      :aria-controls="'panel-' + t.key"
      :data-main-tab="t.key"
      :tabindex="ui.mainTab === t.key ? 0 : -1"
      @click="ui.setMainTab(t.key)"
      @keydown="ui.mainTabKeydown($event)"
    >{{ t.label }}</button>
  </nav>

  <section id="panel-tools" class="mainpanel" role="tabpanel" aria-labelledby="tools-tab" :hidden="ui.mainTab !== 'tools'">
    <div class="layout">
      <ToolListPanel />
      <ParamsPanel />
    </div>
  </section>

  <RunPanel />
  <ConfirmModal />
  <ListModal />
  <ToastHost />
</template>
