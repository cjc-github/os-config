<script setup lang="ts">
import { computed, nextTick, ref } from 'vue'
import { groupLabel, groupSelectionState } from '@/utils/format'
import { useCatalogStore } from '@/stores/catalog'
import { useRunStore } from '@/stores/run'
import { useUiStore } from '@/stores/ui'
import type { Profile, ToolFilter } from '@/types'

const catalog = useCatalogStore()
const run = useRunStore()
const ui = useUiStore()

const listEl = ref<HTMLElement | null>(null)

const groups = computed(() => {
  const map = new Map<string, typeof catalog.filteredTools>()
  catalog.filteredTools.forEach((tool) => {
    const name = tool.group || '其他'
    if (!map.has(name)) map.set(name, [])
    map.get(name)!.push(tool)
  })
  const query = (catalog.search || '').trim().toLowerCase()
  const forcedOpen = Boolean(query || catalog.toolFilter !== 'all')
  return Array.from(map.entries()).map(([name, tools]) => {
    const ids = tools.map((t) => t.id)
    return {
      name,
      tools,
      ids,
      open: catalog.isToolGroupOpen(name),
      forcedOpen,
      st: groupSelectionState(ids, catalog.selectedSet),
    }
  })
})

const adhocGroup = computed(() => {
  const tokens = catalog.adhocTokens
  return tokens.length
    ? {
        name: '内联包',
        tokens,
        open: true,
        forcedOpen: Boolean((catalog.search || '').trim() || catalog.toolFilter !== 'all'),
        st: groupSelectionState(tokens, catalog.selectedSet),
      }
    : null
})

const emptyText = computed(() => {
  if (!groups.value.length && !adhocGroup.value) {
    const query = (catalog.search || '').trim().toLowerCase()
    if (query) return '没有匹配的工具，可调整搜索词或筛选范围'
    if (catalog.toolFilter === 'selected') return '尚未选择任何工具'
    if (catalog.toolFilter === 'installed') return '当前没有已记录安装的工具'
    return '暂无工具'
  }
  return ''
})

const visibleCount = computed(() => catalog.visibleIds.length)
const totalCount = computed(() => catalog.catalog.length)
const scopeText = computed(() => (visibleCount.value === totalCount.value ? `共 ${totalCount.value} 项` : `显示 ${visibleCount.value} / ${totalCount.value} 项`))

function presetLabel(p: Profile): string {
  return p.name + (p.desc ? ` — ${p.desc}` : '')
}

function onPresetChange(ev: Event) {
  const value = (ev.target as HTMLSelectElement).value
  catalog.onPresetChange(value)
}

function setFilter(mode: ToolFilter) {
  catalog.toolFilter = mode
}

async function toggleGroup(name: string) {
  const top = listEl.value?.scrollTop || 0
  catalog.toggleGroupOpen(name)
  await nextTick()
  if (listEl.value) listEl.value.scrollTop = top
}

function onGroupCheck(ids: string[], ev: Event) {
  const checked = (ev.target as HTMLInputElement).checked
  catalog.toggleGroup(ids, checked)
}

function onToolCheck(id: string, ev: Event) {
  const checked = (ev.target as HTMLInputElement).checked
  catalog.toggleTool(id, checked)
}

function onAdhocUncheck(token: string, ev: Event) {
  const checked = (ev.target as HTMLInputElement).checked
  if (!checked) {
    catalog.toggleTool(token, false)
  }
}
</script>

<template>
  <section class="panel tools-panel">
    <div class="panel-head">
      <div class="head-title">
        <h2>工具清单</h2>
        <span id="selection-count" class="selection-pill">已选 {{ catalog.selection.length }}</span>
      </div>
      <div class="head-actions">
        <button
          id="select-all"
          type="button"
          class="ghost tiny"
          :disabled="run.isBusy || !catalog.visibleIds.length"
          @click="catalog.selectAllVisible()"
        >{{ catalog.allVisibleSelected ? '全不选' : '全选' }}</button>
        <button
          id="select-none"
          type="button"
          class="ghost tiny"
          :disabled="run.isBusy || !catalog.selection.length"
          @click="catalog.clearSelection()"
        >清空已选</button>
      </div>
    </div>
    <div class="tool-controls">
      <div class="preset-row">
        <label for="preset">清单</label>
        <select id="preset" aria-label="选择部署清单" :value="catalog.preset" :disabled="run.isBusy" @change="onPresetChange">
          <option value="">自定义选择</option>
          <optgroup label="内置预设">
            <option v-for="p in catalog.builtinProfiles" :key="p.name" :value="p.name">{{ presetLabel(p) }}</option>
          </optgroup>
          <optgroup v-if="catalog.customListOptions.length" label="我的清单">
            <option v-for="p in catalog.customListOptions" :key="p.name" :value="p.name">{{ presetLabel(p) }}</option>
          </optgroup>
        </select>
        <button
          id="manage-lists-btn"
          type="button"
          class="ghost tiny"
          title="新建、编辑或删除我的清单"
          :disabled="run.isBusy"
          @click="ui.openList()"
        >管理清单</button>
      </div>
      <input id="search" v-model="catalog.search" type="search" placeholder="搜索名称、说明或中文分组" autocomplete="off" aria-label="搜索工具">
      <div class="filter-row">
        <div class="filter-chips" role="group" aria-label="工具范围筛选">
          <button
            id="filter-all"
            type="button"
            class="filter-chip"
            :class="{ 'is-on': catalog.toolFilter === 'all' }"
            data-filter="all"
            :aria-pressed="catalog.toolFilter === 'all' ? 'true' : 'false'"
            @click="setFilter('all')"
          >全部</button>
          <button
            id="filter-selected"
            type="button"
            class="filter-chip"
            :class="{ 'is-on': catalog.toolFilter === 'selected' }"
            data-filter="selected"
            :aria-pressed="catalog.toolFilter === 'selected' ? 'true' : 'false'"
            @click="setFilter('selected')"
          >已选 ({{ catalog.selection.length }})</button>
          <button
            id="filter-installed"
            type="button"
            class="filter-chip"
            :class="{ 'is-on': catalog.toolFilter === 'installed' }"
            data-filter="installed"
            :aria-pressed="catalog.toolFilter === 'installed' ? 'true' : 'false'"
            @click="setFilter('installed')"
          >已安装 ({{ catalog.installedIds.size }})</button>
        </div>
        <span id="visible-scope" class="scope-hint">{{ scopeText }}</span>
      </div>
    </div>

    <div id="tool-list" ref="listEl" class="tool-list">
      <div v-for="g in groups" :key="g.name" class="tool-group" :data-group="g.name">
        <div class="tool-group-head">
          <button
            type="button"
            class="tool-group-toggle"
            :aria-expanded="g.open ? 'true' : 'false'"
            :disabled="g.forcedOpen"
            :title="g.forcedOpen ? '搜索或筛选时分组自动展开' : undefined"
            @click="toggleGroup(g.name)"
          >
            <span class="group-chevron" :class="{ 'is-open': g.open }" aria-hidden="true">
              <svg viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
                <path d="M4.5 2.75 7.75 6 4.5 9.25" />
              </svg>
            </span>
            <span class="tool-group-title">{{ groupLabel(g.name) }}</span>
            <span class="tool-group-count">{{ g.st.selected }}/{{ g.st.total }}</span>
          </button>
          <label v-if="g.ids.length" class="group-check">
            <input
              type="checkbox"
              :checked="g.st.checked"
              v-indeterminate="g.st.indeterminate"
              :disabled="run.isBusy"
              :title="'选中/取消本组当前显示的 ' + g.ids.length + ' 项'"
              @change="onGroupCheck(g.ids, $event)"
            >
            <span class="group-check-text">全选</span>
          </label>
        </div>
        <div v-if="g.open" class="tool-group-body">
          <label v-for="tool in g.tools" :key="tool.id" class="tool-row" :class="{ 'is-selected': catalog.selectedSet.has(tool.id) }">
            <input
              type="checkbox"
              :value="tool.id"
              :checked="catalog.selectedSet.has(tool.id)"
              :disabled="run.isBusy"
              @change="onToolCheck(tool.id, $event)"
            >
            <span class="tool-text">
              <span class="tool-id">{{ tool.id }}</span>
              <span v-if="tool.desc" class="tool-desc">{{ tool.desc }}</span>
            </span>
            <span v-if="catalog.installedIds.has(tool.id) || tool.sudo" class="tool-tags">
              <span v-if="catalog.installedIds.has(tool.id)" class="installed-tag">已安装</span>
              <span v-if="tool.sudo" class="sudo-tag">sudo</span>
            </span>
          </label>
        </div>
      </div>

      <div v-if="adhocGroup" class="tool-group" data-group="内联包">
        <div class="tool-group-head">
          <button
            type="button"
            class="tool-group-toggle"
            aria-expanded="true"
            :disabled="adhocGroup.forcedOpen"
            :title="adhocGroup.forcedOpen ? '搜索或筛选时分组自动展开' : undefined"
          >
            <span class="group-chevron is-open" aria-hidden="true">
              <svg viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
                <path d="M4.5 2.75 7.75 6 4.5 9.25" />
              </svg>
            </span>
            <span class="tool-group-title">{{ groupLabel('内联包') }}</span>
            <span class="tool-group-count">{{ adhocGroup.st.selected }}/{{ adhocGroup.st.total }}</span>
          </button>
          <label class="group-check">
            <input
              type="checkbox"
              :checked="adhocGroup.st.checked"
              v-indeterminate="adhocGroup.st.indeterminate"
              :disabled="run.isBusy"
              title="选中/取消本组当前显示的内联包"
              @change="onGroupCheck(adhocGroup.tokens, $event)"
            >
            <span class="group-check-text">全选</span>
          </label>
        </div>
        <div class="tool-group-body">
          <label v-for="token in adhocGroup.tokens" :key="token" class="tool-row is-selected">
            <input
              type="checkbox"
              :value="token"
              :checked="true"
              :disabled="run.isBusy"
              @change="onAdhocUncheck(token, $event)"
            >
            <span class="tool-id">{{ token }}</span>
          </label>
        </div>
      </div>

      <p v-if="emptyText" class="empty-hint">{{ emptyText }}</p>
    </div>

    <details id="adhoc-details" class="adhoc-details">
      <summary>添加内联包（apt: / npm: / snap:）</summary>
      <div class="adhoc-body">
        <div class="adhoc-row">
          <input
            id="adhoc-input"
            v-model="catalog.adhocInput"
            type="text"
            placeholder="apt:jq 或 npm:@scope/pkg"
            autocomplete="off"
            :disabled="run.isBusy"
            @keydown.enter.prevent="catalog.addAdhoc()"
          >
          <button id="adhoc-add" type="button" class="ghost" :disabled="run.isBusy" @click="catalog.addAdhoc()">添加</button>
        </div>
      </div>
    </details>
  </section>
</template>
