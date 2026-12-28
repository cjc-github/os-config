<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { apiFetch, toast } from '@/api/client'
import { customProfiles, sameToolSet } from '@/utils/format'
import { useCatalogStore } from '@/stores/catalog'
import { useRunStore } from '@/stores/run'
import { useUiStore } from '@/stores/ui'
import type { Profile } from '@/types'

const catalog = useCatalogStore()
const run = useRunStore()
const ui = useUiStore()

const listModalName = ref('')
const listDraftName = ref('')
const listDraftDesc = ref('')
const listDeleteArmed = ref(false)
const listSaving = ref(false)
const nameInputEl = ref<HTMLInputElement | null>(null)

let listDeleteTimer: number | null = null

const customs = computed(() => customProfiles(catalog.profiles))
const current = computed<Profile | null>(() => customs.value.find((p) => p.name === listModalName.value) || null)

const saveBtnText = computed(() => (current.value ? '保存名称与说明' : '保存当前勾选为新清单'))
const deleteBtnText = computed(() => (listDeleteArmed.value ? '再点一次确认删除' : '删除清单'))

function disarmDelete() {
  listDeleteArmed.value = false
  if (listDeleteTimer !== null) {
    window.clearTimeout(listDeleteTimer)
    listDeleteTimer = null
  }
}

function selectInModal(name: string) {
  listModalName.value = name || ''
  disarmDelete()
  const item = customs.value.find((p) => p.name === listModalName.value)
  listDraftName.value = item ? item.name : ''
  listDraftDesc.value = item ? (item.desc || '') : ''
}

watch(() => ui.listOpen, async (open, prev) => {
  if (!open || prev) return
  const activePreset = catalog.preset
  const activeCustom = customs.value.find((p) => p.name === activePreset)
  selectInModal(activeCustom ? activeCustom.name : '')
  await nextTick()
  nameInputEl.value?.focus()
  try {
    await catalog.refreshProfiles(activePreset)
  } catch (err) {
    // apiFetch 已提示错误
  }
  if (!ui.listOpen) return
  if (listModalName.value && !customs.value.some((p) => p.name === listModalName.value)) {
    selectInModal('')
  }
})

watch(() => ui.listOpen, (open) => {
  if (!open) disarmDelete()
})

function close() {
  ui.closeList()
}

function newList() {
  selectInModal('')
  nextTick(() => nameInputEl.value?.focus())
}

async function applyCurrent() {
  if (run.isBusy || !current.value) return
  const profile = current.value
  close()
  catalog.applyProfileSelection(profile)
}

async function saveList(overwriteTools: boolean) {
  if (listSaving.value) return
  const editing = current.value
  const name = listDraftName.value.trim()
  const desc = listDraftDesc.value.trim()
  if (!name) {
    toast('请填写清单名称', 'warn')
    nameInputEl.value?.focus()
    return
  }
  const body: Record<string, unknown> = { name, desc }
  if (!editing || overwriteTools) {
    body.tools = catalog.selection.slice()
    if (!(body.tools as string[]).length) {
      toast('当前未勾选任何工具，无法保存到清单', 'warn')
      return
    }
  }
  listSaving.value = true
  try {
    const res = editing
      ? await apiFetch<any>('PUT', '/api/lists/' + encodeURIComponent(editing.name), body)
      : await apiFetch<any>('POST', '/api/lists', body)
    const saved = res.list as Profile
    const keepValue = (!editing || overwriteTools || sameToolSet(saved.tools, catalog.selection))
      ? saved.name
      : (catalog.preset === editing.name ? '' : catalog.preset)
    await catalog.refreshProfiles(keepValue)
    selectInModal(saved.name)
    toast(editing ? `已保存清单「${saved.name}」` : `已新建清单「${saved.name}」`, 'ok')
  } catch (err) {
    // apiFetch 已弹出具体错误提示
  } finally {
    listSaving.value = false
  }
}

async function deleteList() {
  const name = listModalName.value
  if (!name || listSaving.value) return
  if (!listDeleteArmed.value) {
    listDeleteArmed.value = true
    listDeleteTimer = window.setTimeout(() => {
      listDeleteArmed.value = false
      listDeleteTimer = null
    }, 4000)
    return
  }
  listSaving.value = true
  try {
    await apiFetch('DELETE', '/api/lists/' + encodeURIComponent(name))
    disarmDelete()
    await catalog.refreshProfiles(catalog.preset === name ? '' : catalog.preset)
    selectInModal('')
    toast(`已删除清单「${name}」`, 'ok')
  } catch (err) {
    // apiFetch 已弹出具体错误提示
  } finally {
    listSaving.value = false
  }
}

function onKeydown(ev: KeyboardEvent) {
  if (ev.key === 'Escape') {
    ev.preventDefault()
    close()
    return
  }
  if (ev.key !== 'Tab') return
  const modal = document.getElementById('list-modal')
  if (!modal) return
  const focusables = Array.from(modal.querySelectorAll<HTMLElement>('button, input, summary'))
    .filter((el) => !(el as HTMLButtonElement).disabled && !el.hidden && el.getClientRects().length > 0)
  if (!focusables.length) return
  const index = focusables.indexOf(document.activeElement as HTMLElement)
  if (ev.shiftKey && index <= 0) {
    ev.preventDefault()
    focusables[focusables.length - 1].focus()
  } else if (!ev.shiftKey && index === focusables.length - 1) {
    ev.preventDefault()
    focusables[0].focus()
  }
}
</script>

<template>
  <Teleport to="body">
    <div
      id="list-modal"
      class="modal"
      :hidden="!ui.listOpen"
      @click.self="close"
      @keydown="onKeydown"
    >
      <div class="modal-card list-modal-card" role="dialog" aria-modal="true" aria-labelledby="list-modal-title">
        <div class="list-modal-head">
          <h3 id="list-modal-title">管理我的清单</h3>
          <button id="list-modal-close" type="button" class="ghost tiny" @click="close">关闭</button>
        </div>
        <p class="hint list-storage-hint">内置预设只读；自定义清单保存在本地 config/custom-lists.json（不进 git），在工具页下拉框可随时切换。</p>
        <div class="list-modal-grid">
          <div class="list-sidebar">
            <div class="list-sidebar-head">
              <strong>我的清单</strong>
              <button id="list-new-btn" type="button" class="ghost tiny" @click="newList">+ 新建</button>
            </div>
            <div id="list-items" class="list-items">
              <p v-if="!customs.length" class="list-empty">还没有自定义清单。勾选工具后，在右侧起个名字保存即可。</p>
              <button
                v-for="item in customs"
                :key="item.name"
                type="button"
                class="list-item"
                :class="{ 'is-active': item.name === listModalName }"
                @click="selectInModal(item.name)"
              >
                <div class="list-item-title">
                  <span>{{ item.name }}</span>
                  <span class="list-item-meta">{{ (item.tools || []).length }} 项</span>
                </div>
                <div v-if="item.desc" class="list-item-desc">{{ item.desc }}</div>
              </button>
            </div>
            <details class="list-builtin-details">
              <summary>查看内置预设（只读）</summary>
              <div id="list-builtin-items" class="list-builtin-items">
                <div v-for="p in catalog.builtinProfiles" :key="p.name" class="list-builtin-item">
                  <div style="color: var(--text)">{{ p.name }}（{{ (p.tools || []).length }} 项）</div>
                  <div v-if="p.desc">{{ p.desc }}</div>
                </div>
              </div>
            </details>
          </div>
          <div class="list-editor">
            <div class="list-field">
              <label for="list-name">清单名称</label>
              <input id="list-name" ref="nameInputEl" v-model="listDraftName" type="text" maxlength="40" placeholder="例如：我的 AI 开发环境" autocomplete="off">
            </div>
            <div class="list-field">
              <label for="list-desc">说明（可选）</label>
              <input id="list-desc" v-model="listDraftDesc" type="text" maxlength="120" placeholder="一句话说明这份清单" autocomplete="off">
            </div>
            <div class="list-current-box">
              <div class="list-current-title">当前页面勾选</div>
              <p id="list-current-summary" class="hint">{{ catalog.listSummaryText() }}</p>
            </div>
            <div class="list-editor-actions">
              <button
                id="list-apply-btn"
                type="button"
                class="primary"
                :hidden="!current || run.isBusy"
                :disabled="listSaving || run.isBusy"
                @click="applyCurrent"
              >应用此清单</button>
              <button
                id="list-save-btn"
                type="button"
                class="ghost"
                :disabled="listSaving"
                @click="saveList(false)"
              >{{ saveBtnText }}</button>
              <button
                id="list-overwrite-btn"
                type="button"
                class="ghost"
                :hidden="!current || run.isBusy"
                :disabled="listSaving || run.isBusy"
                @click="saveList(true)"
              >用当前勾选覆盖工具</button>
              <button
                id="list-delete-btn"
                type="button"
                class="ghost danger-outline"
                :hidden="!current"
                :disabled="listSaving"
                @click="deleteList"
              >{{ deleteBtnText }}</button>
            </div>
            <p class="hint list-editor-note">「新建/保存」会把右侧显示的当前页面勾选存成清单；已有清单可单独改名称与说明，或用当前勾选覆盖工具。</p>
          </div>
        </div>
      </div>
    </div>
  </Teleport>
</template>
