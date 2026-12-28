<script setup lang="ts">
import { useToastStore } from '@/stores/toast'

const toastStore = useToastStore()
</script>

<template>
  <Teleport to="body">
    <div id="toasts" class="toasts" aria-live="polite">
      <div v-for="item in toastStore.items" :key="item.id" :class="'toast ' + item.kind">{{ item.message }}</div>
    </div>
  </Teleport>
</template>
