<script setup lang="ts">
import { useCatalogStore } from '@/stores/catalog'
import { useRunStore } from '@/stores/run'
import ParamFieldRow from '@/components/ParamFieldRow.vue'

const catalog = useCatalogStore()
const run = useRunStore()

function onGroupToggle(id: string, ev: Event) {
  const open = (ev.target as HTMLDetailsElement).open
  if (open) {
    catalog.collapsedGroups = catalog.collapsedGroups.filter((g) => g !== id)
  } else if (!catalog.collapsedGroups.includes(id)) {
    catalog.collapsedGroups.push(id)
  }
}

function onClearSecretsChange(ev: Event) {
  const checked = (ev.target as HTMLInputElement).checked
  catalog.clearSecretsChecked = checked
  catalog.applyClearSecrets(checked)
}
</script>

<template>
  <section class="panel params-panel">
    <div class="panel-head">
      <div class="head-title">
        <h2>参数</h2>
        <span id="param-count" class="selection-pill" :hidden="catalog.paramCount === 0">已修改 {{ catalog.paramCount }}</span>
      </div>
      <div class="head-actions">
        <button
          id="fetch-versions-btn"
          type="button"
          class="ghost tiny"
          :hidden="!catalog.showFetchVersions"
          :disabled="catalog.latestFetching"
          @click="catalog.fetchLatestVersions()"
        >{{ catalog.latestFetching ? '查询中…' : '获取最新版本' }}</button>
      </div>
    </div>
    <div id="params-scroll" class="params-scroll">
      <div id="params" class="params">
        <div v-if="!catalog.visibleGroups.length" class="params-empty">
          <p class="params-empty-title">所选工具没有需要调整的参数</p>
          <p class="hint">可直接使用下方执行选项运行；选择 Node.js、Git、代理、镜像源等工具时会在这里显示对应参数。</p>
        </div>
        <details
          v-for="g in catalog.visibleGroups"
          :key="g.id"
          class="param-group"
          :open="!catalog.collapsedGroups.includes(g.id)"
          @toggle="onGroupToggle(g.id, $event)"
        >
          <summary class="param-group-title">{{ g.title || g.id }}</summary>
          <ParamFieldRow v-for="f in (g.fields || [])" :key="f.key" :field="f" />
        </details>
      </div>
    </div>
    <div class="options exec-options">
      <div class="options-title">执行选项</div>
      <div class="options-grid">
        <label class="check-line">
          <input id="keep-going" v-model="run.keepGoing" type="checkbox">
          <span>失败后继续其余项</span>
        </label>
        <label class="check-line">
          <input id="verify-after" v-model="run.verifyAfter" type="checkbox">
          <span>安装后自动校验</span>
        </label>
        <label class="check-line">
          <input id="force" v-model="run.force" type="checkbox">
          <span>强制重新执行</span>
        </label>
        <label id="clear-secrets-wrap" class="check-line" :hidden="!catalog.hasSecretField">
          <input id="clear-secrets" type="checkbox" :checked="catalog.clearSecretsChecked" @change="onClearSecretsChange">
          <span>清除已保存的口令</span>
        </label>
      </div>
      <p id="keep-going-hint" class="hint">
        {{ run.keepGoing ? '开启时：某项失败后继续执行其余项；关闭后遇错立即停止并回滚。' : '关闭时：遇到失败立即停止并回滚本次已修改的文件。' }}
      </p>
    </div>
  </section>
</template>
