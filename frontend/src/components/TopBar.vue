<script setup lang="ts">
import { computed } from 'vue'
import type { PlanItem } from '@/types'
import { useCatalogStore } from '@/stores/catalog'
import { useRunStore } from '@/stores/run'
import { useUiStore } from '@/stores/ui'

const catalog = useCatalogStore()
const run = useRunStore()
const ui = useUiStore()

const items = computed<PlanItem[]>(() => {
  if (run.planState !== 'ok' || !run.lastPlan || !run.lastPlan.items) return []
  return run.lastPlan.items
})

function isDep(item: PlanItem): boolean {
  return Boolean(!item.selected && item.required_by && item.required_by.length)
}

function depTitle(item: PlanItem): string | undefined {
  if (!isDep(item)) return undefined
  return '由 ' + (item.required_by || []).join('、') + ' 依赖引入'
}

const depDetails = computed(() => {
  const list: string[] = []
  items.value.forEach((item) => {
    if (isDep(item)) {
      const by = (item.required_by || []).join('、')
      list.push(`${item.id}（由 ${by} 依赖引入）`)
    }
  })
  return list
})

const depBannerText = computed(() => (depDetails.value.length ? `依赖引入 ${depDetails.value.length} 项：${depDetails.value.join('；')}` : ''))
const showEmptyHint = computed(() => run.planState === 'empty' || (run.planState === 'ok' && !items.value.length))
const showFailedHint = computed(() => run.planState === 'failed' || (run.planState === 'ok' && false))

function onVerbChange() {
  run.runPlan()
}

function onSudoClick() {
  if (run.running) return
  ui.renderSudo(true)
}
</script>

<template>
  <header class="topbar">
    <div class="topbar-main">
      <div class="brand-area">
        <div class="brand">
          <strong>os-config</strong>
          <span class="muted">本机开发环境配置</span>
        </div>
        <div class="status">
          <span id="run-state" class="pill" :class="{ busy: run.running }">{{ run.running ? '运行中' : '空闲' }}</span>
          <button
            id="sudo-badge"
            type="button"
            :class="ui.sudoClass"
            :title="ui.sudoTitle"
            :hidden="ui.sudoHidden"
            @click="onSudoClick"
          >{{ ui.sudoText }}</button>
        </div>
      </div>
      <div class="run-controls">
        <label class="verb-label" for="verb">操作</label>
        <select id="verb" v-model="run.verb" aria-label="执行动词" title="选择要执行的动词" @change="onVerbChange">
          <option value="install">安装</option>
          <option value="update">更新</option>
          <option value="remove">卸载</option>
          <option value="verify">校验</option>
          <option value="status">状态</option>
        </select>
        <button
          id="run-btn"
          type="button"
          :class="run.verb === 'remove' ? 'danger' : 'primary'"
          :disabled="run.isBusy || catalog.selection.length === 0"
          @click="run.requestRunButton()"
        >{{ run.runButtonLabel }}</button>
      </div>
    </div>
    <div class="planbar">
      <span class="planbar-label">执行计划</span>
      <div id="plan-summary" class="plan-strip" aria-live="polite">
        <span v-if="showEmptyHint || (showFailedHint && !catalog.selection.length)" class="hint">未选择任何工具</span>
        <span v-else-if="run.planState === 'failed'" class="hint">计划生成失败</span>
        <template v-else>
          <span
            v-for="item in items"
            :key="item.id"
            class="plan-chip"
            :class="{ 'is-dep': isDep(item) }"
            :title="depTitle(item)"
          >
            <span class="plan-id">{{ item.id }}</span>
            <span v-if="item.selected" class="tag tag-selected">主动</span>
            <span v-else-if="isDep(item)" class="tag tag-dep">依赖</span>
            <span v-if="item.status && item.status !== 'planned'" class="plan-status" :class="'status-' + item.status">{{ item.status }}</span>
          </span>
        </template>
      </div>
      <div id="dep-banner" class="plan-note" :hidden="!depDetails.length" :title="depBannerText">{{ depBannerText }}</div>
      <button id="plan-btn" type="button" class="ghost tiny" title="重新生成执行计划" :disabled="run.isBusy" @click="run.runPlan()">刷新计划</button>
    </div>
  </header>
</template>
