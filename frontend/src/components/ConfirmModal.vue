<script setup lang="ts">
import { useUiStore } from '@/stores/ui'

const ui = useUiStore()

async function onOk() {
  await useRunOk()
}

async function useRunOk() {
  ui.closeConfirm()
  await ui.runConfirmAction()
}

function onKeydown(ev: KeyboardEvent) {
  if (ev.key === 'Escape') {
    ev.preventDefault()
    ui.closeConfirm()
    return
  }
  if (ev.key !== 'Tab') return
  const cancel = document.getElementById('confirm-cancel')
  const ok = document.getElementById('confirm-ok')
  const focusables = [cancel, ok].filter(Boolean) as HTMLElement[]
  const index = focusables.indexOf(document.activeElement as HTMLElement)
  if (ev.shiftKey && index <= 0) {
    ev.preventDefault()
    focusables[focusables.length - 1]?.focus()
  } else if (!ev.shiftKey && index === focusables.length - 1) {
    ev.preventDefault()
    focusables[0]?.focus()
  }
}
</script>

<template>
  <Teleport to="body">
    <div
      id="confirm-modal"
      class="modal"
      :hidden="!ui.confirmOpen"
      @click.self="ui.closeConfirm()"
      @keydown="onKeydown"
    >
      <div class="modal-card" role="dialog" aria-modal="true" aria-labelledby="confirm-title">
        <h3 id="confirm-title">确认卸载</h3>
        <p id="confirm-text">{{ ui.confirmText }}</p>
        <div class="actions">
          <button id="confirm-cancel" type="button" class="ghost" @click="ui.closeConfirm()">取消</button>
          <button id="confirm-ok" type="button" class="danger" @click="onOk">确认卸载</button>
        </div>
      </div>
    </div>
  </Teleport>
</template>
