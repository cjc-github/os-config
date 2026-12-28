<script setup lang="ts">
import { computed, ref } from 'vue'
import { isLatestVersion } from '@/utils/format'
import { useCatalogStore } from '@/stores/catalog'
import type { ParamField } from '@/types'

const props = defineProps<{ field: ParamField }>()
const catalog = useCatalogStore()

const inputEl = ref<HTMLInputElement | HTMLSelectElement | null>(null)
const lastSpecific = ref(
  isLatestVersion(catalog.currentValue(props.field))
    ? catalog.defaultValue(props.field)
    : catalog.currentValue(props.field),
)
// 口令「恢复默认」后提示占位符（与旧版一致）
const secretResetDefault = ref(false)

const inputValue = computed<string>({
  get: () => catalog.currentValue(props.field),
  set: (value: string) => {
    secretResetDefault.value = false
    catalog.commitParam(props.field, value)
  },
})

const isSelect = computed(() => props.field.type === 'select' && Array.isArray(props.field.options))
const inputType = computed(() => (props.field.secret ? 'password' : (props.field.type || 'text')))

function optText(opt: string | { label?: string; value?: string }): string {
  if (typeof opt === 'string') return opt
  return opt.label || opt.value || ''
}

function optValue(opt: string | { label?: string; value?: string }): string {
  if (typeof opt === 'string') return opt
  return opt.value !== undefined ? opt.value : (opt.label || '')
}

const placeholder = computed(() => {
  if (props.field.allow_latest) {
    return isLatest.value ? 'latest' : (props.field.placeholder || '')
  }
  if (!props.field.secret) return props.field.placeholder || ''
  if (catalog.clearSecretsApplied.includes(props.field.key) && catalog.secrets[props.field.key]) {
    return '将清除已保存的口令'
  }
  if (secretResetDefault.value) return '保存后恢复为默认'
  if (Object.prototype.hasOwnProperty.call(catalog.secrets, props.field.key) && catalog.secrets[props.field.key]) {
    return '已设置（输入新值以覆盖）'
  }
  return props.field.placeholder || ''
})

const isLatest = computed(() => isLatestVersion(inputValue.value))
const isPin = computed(() => !isLatest.value)

const versionHint = computed(() => {
  const def = catalog.defaultValue(props.field)
  return isLatest.value
    ? '跟随最新版（latest）：已安装时「安装」会跳过，升级到最新请用「更新」动词或勾选强制重装。'
    : `锁定到指定版本号；仓库默认版本为 ${def || props.field.placeholder || '—'}。`
})

const latestInfo = computed(() => catalog.latestVersions[props.field.key])
const sameVersion = computed(() => {
  const info = latestInfo.value
  if (!info) return false
  const cur = inputValue.value.trim().replace(/^v/, '')
  return !isLatest.value && cur === String(info.latest).replace(/^v/, '')
})

function switchLatest() {
  if (!isLatest.value && inputValue.value) lastSpecific.value = inputValue.value
  inputValue.value = 'latest'
}

function switchPin() {
  if (isLatest.value) {
    inputValue.value = lastSpecific.value || catalog.defaultValue(props.field) || props.field.placeholder || ''
  }
  inputEl.value?.focus()
}

function fillLatest() {
  if (!latestInfo.value) return
  lastSpecific.value = latestInfo.value.latest
  inputValue.value = latestInfo.value.latest
}

function onReset() {
  catalog.resetParam(props.field)
  if (props.field.secret) {
    secretResetDefault.value = !(catalog.clearSecretsApplied.includes(props.field.key) && catalog.secrets[props.field.key])
  } else {
    secretResetDefault.value = false
  }
}
</script>

<template>
  <div class="param-row">
    <label class="param-label" :for="'param-' + field.key">{{ field.label || field.key }}</label>

    <div v-if="field.allow_latest" class="version-field">
      <div class="version-switch" role="group" :aria-label="(field.label || field.key) + '方式'">
        <button
          type="button"
          class="seg-btn"
          :class="{ 'is-on': isLatest }"
          :aria-pressed="isLatest ? 'true' : 'false'"
          @click="switchLatest"
        >最新版本</button>
        <button
          type="button"
          class="seg-btn"
          :class="{ 'is-on': isPin }"
          :aria-pressed="isPin ? 'true' : 'false'"
          @click="switchPin"
        >指定版本</button>
      </div>
      <input
        v-if="!isSelect"
        :id="'param-' + field.key"
        ref="inputEl"
        v-model="inputValue"
        :type="inputType"
        :placeholder="placeholder"
        :disabled="isLatest"
        :autocomplete="field.secret ? 'new-password' : undefined"
      >
      <select
        v-else
        :id="'param-' + field.key"
        ref="inputEl"
        v-model="inputValue"
        :disabled="isLatest"
      >
        <option v-for="opt in (field.options || [])" :key="optValue(opt)" :value="optValue(opt)">{{ optText(opt) }}</option>
      </select>
      <div class="version-hint">{{ versionHint }}</div>
      <div class="version-latest-row">
        <span v-if="!latestInfo">{{ catalog.latestFetching ? '正在查询远端最新版本…' : '远端最新版：点击右上角「获取最新版本」查询' }}</span>
        <span v-else-if="latestInfo.error" class="is-error">最新版查询失败：{{ latestInfo.error }}</span>
        <template v-else>
          <span>npm 最新版：{{ latestInfo.latest }}</span>
          <button type="button" class="ghost tiny" :disabled="sameVersion" @click="fillLatest">
            {{ sameVersion ? '当前已是此版本' : '填入 ' + latestInfo.latest }}
          </button>
        </template>
      </div>
    </div>

    <div v-else-if="field.hint" class="field-stack">
      <input
        v-if="!isSelect"
        :id="'param-' + field.key"
        ref="inputEl"
        v-model="inputValue"
        :type="inputType"
        :placeholder="placeholder"
        :autocomplete="field.secret ? 'new-password' : undefined"
      >
      <select v-else :id="'param-' + field.key" ref="inputEl" v-model="inputValue">
        <option v-for="opt in (field.options || [])" :key="optValue(opt)" :value="optValue(opt)">{{ optText(opt) }}</option>
      </select>
      <div class="version-hint">{{ field.hint }}</div>
    </div>

    <template v-else>
      <input
        v-if="!isSelect"
        :id="'param-' + field.key"
        ref="inputEl"
        v-model="inputValue"
        :type="inputType"
        :placeholder="placeholder"
        :autocomplete="field.secret ? 'new-password' : undefined"
      >
      <select v-else :id="'param-' + field.key" ref="inputEl" v-model="inputValue">
        <option v-for="opt in (field.options || [])" :key="optValue(opt)" :value="optValue(opt)">{{ optText(opt) }}</option>
      </select>
    </template>

    <button type="button" class="ghost tiny" @click="onReset">恢复默认</button>
  </div>
</template>
