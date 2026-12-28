<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { historyRunSummary, statusLabel } from '@/utils/format'
import { useRunStore } from '@/stores/run'
import { useUiStore } from '@/stores/ui'
import type { ResultEntry, RunTab } from '@/types'

const run = useRunStore()
const ui = useUiStore()

const logEl = ref<HTMLElement | null>(null)
onMounted(() => run.attachLogElement(logEl.value))
onBeforeUnmount(() => run.attachLogElement(null))

const TABS: Array<{ key: RunTab; label: string }> = [
  { key: 'results', label: '结果' },
  { key: 'log', label: '实时日志' },
  { key: 'history', label: '历史' },
]

const logFilterModel = computed({
  get: () => run.logFilter,
  set: (value: string) => run.setLogFilter(value),
})

function entryOf(id: string): ResultEntry {
  return run.results[id] || { install: null, verify: null }
}

function installStatus(id: string): string {
  return entryOf(id).install || 'not_run'
}

function verifyStatus(id: string): string {
  return entryOf(id).verify || 'not_run'
}

function isFailed(id: string): boolean {
  const e = entryOf(id)
  return e.install === 'failed' || e.verify === 'failed'
}

function onRowClick(id: string, ev: MouseEvent) {
  const target = ev.target as HTMLElement | null
  if (target && typeof target.closest === 'function' && target.closest('button')) return
  if (isFailed(id)) run.highlightLog(id)
}
</script>

<template>
  <section id="panel-runs" class="mainpanel" role="tabpanel" aria-labelledby="runs-tab" :hidden="ui.mainTab !== 'runs'">
    <section class="panel workspace">
      <div v-if="run.rollingBack" class="rollback-banner">已回滚：安装失败，以下变更已撤销</div>
      <div class="tabbar" role="tablist" aria-label="运行详情">
        <button
          v-for="t in TABS"
          :id="t.key + '-tab'"
          :key="t.key"
          class="tab"
          :class="{ 'is-active': ui.tab === t.key }"
          type="button"
          role="tab"
          :aria-selected="ui.tab === t.key ? 'true' : 'false'"
          :aria-controls="'panel-' + t.key"
          :data-tab="t.key"
          :data-state="t.key === 'results' ? (run.resultSummary.state || undefined) : undefined"
          :tabindex="ui.tab === t.key ? 0 : -1"
          @click="ui.setTab(t.key)"
          @keydown="ui.tabKeydown($event)"
        >
          <template v-if="t.key === 'results'">
            结果 <span id="results-count" class="tab-count">{{ run.resultSummary.count }}</span>
          </template>
          <template v-else-if="t.key === 'log'">
            实时日志 <span id="log-state" class="tab-live" :hidden="run.logStateHidden"></span>
          </template>
          <template v-else>历史</template>
        </button>
        <span id="current-item" class="current-item" :hidden="!run.currentItemVisible">{{ run.currentItemText }}</span>
      </div>

      <div id="panel-results" class="tab-panel" role="tabpanel" aria-labelledby="results-tab" :hidden="ui.tab !== 'results'">
        <div id="history-banner" class="history-banner" :hidden="!(run.viewingHistory && run.viewedRunId)">
          <span class="history-banner-text">正在回看历史记录：{{ run.viewedRunId }}</span>
          <button type="button" class="ghost tiny" @click="run.exitHistoryView()">退出回看</button>
        </div>
        <div class="panel-head">
          <span id="result-summary" class="hint">{{ run.resultSummary.text }}</span>
          <span class="hint">点击失败行可在日志中定位</span>
        </div>
        <div id="results-scroll" class="results-scroll">
          <table class="results">
            <thead>
              <tr><th>工具</th><th>安装结果</th><th>校验结果</th></tr>
            </thead>
            <tbody id="results">
              <tr v-if="!run.resultIds.length">
                <td colspan="3" class="hint">尚未选择工具</td>
              </tr>
              <tr
                v-for="id in run.resultIds"
                :key="id"
                :class="{ 'failed-row': isFailed(id) }"
                @click="onRowClick(id, $event)"
              >
                <td class="result-id-cell">
                  <span class="result-id">{{ id }}</span>
                  <button
                    v-if="isFailed(id)"
                    type="button"
                    class="tiny ghost log-jump"
                    :aria-label="'在日志中定位 ' + id"
                    @click.stop="run.highlightLog(id)"
                  >日志</button>
                </td>
                <td class="status-cell">
                  <span class="status" :class="'status-' + installStatus(id)">{{ statusLabel(installStatus(id)) }}</span>
                </td>
                <td class="status-cell">
                  <span class="status" :class="'status-' + verifyStatus(id)">{{ statusLabel(verifyStatus(id), 'verify') }}</span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <div id="panel-log" class="tab-panel" role="tabpanel" aria-labelledby="log-tab" :hidden="ui.tab !== 'log'">
        <div class="panel-head">
          <span class="hint">引擎输出会实时写入这里，运行结束后仍可复制或下载。</span>
          <div class="head-actions">
            <input id="log-filter" v-model="logFilterModel" type="search" class="log-filter" placeholder="过滤日志关键字" aria-label="过滤日志关键字">
            <label class="check-line compact">
              <input id="autoscroll" v-model="run.autoscroll" type="checkbox">
              <span>自动滚动</span>
            </label>
            <button id="log-copy" type="button" class="ghost" @click="run.copyLog()">复制</button>
            <button id="log-download" type="button" class="ghost" @click="run.downloadLog()">下载</button>
          </div>
        </div>
        <div id="log" ref="logEl" class="log" tabindex="0" @scroll="run.onLogScroll($event)"></div>
      </div>

      <div id="panel-history" class="tab-panel" role="tabpanel" aria-labelledby="history-tab" :hidden="ui.tab !== 'history'">
        <div class="panel-head">
          <span class="hint">点击一条运行记录可回看结果与日志，不会改变当前选择。</span>
          <button id="history-refresh" type="button" class="ghost" @click="run.refreshHistory()">刷新</button>
        </div>
        <div id="history" class="history">
          <p v-if="!run.historyRuns.length" class="hint">暂无历史记录</p>
          <div v-for="g in run.historyGroups" :key="g.date" class="history-group">
            <div class="history-date">
              {{ g.date }}<span class="history-count">{{ g.items.length }} 次</span>
            </div>
            <button
              v-for="entry in g.items"
              :key="entry.run.run_id"
              type="button"
              class="history-row"
              :class="{ 'is-viewing': run.viewingHistory && run.viewedRunId === entry.run.run_id }"
              :data-run-id="entry.run.run_id || ''"
              :disabled="run.isBusy"
              :title="run.isBusy ? '执行中无法回看历史' : (entry.run.run_id || '')"
              @click="run.loadHistory(entry.run.run_id)"
            >
              <div class="history-row-top">
                <div class="history-left">
                  <span class="history-id">{{ entry.time }}</span>
                  <span class="history-verb">{{ historyRunSummary(entry.run).verbText }}</span>
                  <span class="history-badge" :class="'is-' + historyRunSummary(entry.run).state">{{ historyRunSummary(entry.run).badge }}</span>
                </div>
                <span v-if="historyRunSummary(entry.run).statsText" class="history-meta">{{ historyRunSummary(entry.run).statsText }}</span>
              </div>
              <div v-if="historyRunSummary(entry.run).pickText" class="history-pick">{{ historyRunSummary(entry.run).pickText }}</div>
            </button>
          </div>
        </div>
      </div>
    </section>
  </section>
</template>
