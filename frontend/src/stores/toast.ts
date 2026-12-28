import { defineStore } from 'pinia'
import type { ToastItem } from '@/types'

export const useToastStore = defineStore('toast', {
  state: () => ({
    items: [] as ToastItem[],
    nextId: 1,
  }),
  actions: {
    push(message: string, kind = 'info') {
      const id = this.nextId++
      this.items.push({ id, message, kind })
      window.setTimeout(() => this.remove(id), 4500)
    },
    remove(id: number) {
      const index = this.items.findIndex((t) => t.id === id)
      if (index !== -1) this.items.splice(index, 1)
    },
  },
})
