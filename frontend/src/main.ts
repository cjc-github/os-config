import { createApp } from 'vue'
import { createPinia } from 'pinia'
import App from '@/App.vue'
import { setToastHandler } from '@/api/client'
import { useToastStore } from '@/stores/toast'
import './styles/main.css'

const app = createApp(App)
const pinia = createPinia()
app.use(pinia)

setToastHandler((message, kind) => {
  useToastStore().push(message, kind)
})

// 三态分组勾选框需要设置 DOM property（HTML 属性无法表达 indeterminate）
app.directive('indeterminate', {
  mounted(el: HTMLInputElement, binding: { value: boolean }) {
    el.indeterminate = Boolean(binding.value)
  },
  updated(el: HTMLInputElement, binding: { value: boolean }) {
    el.indeterminate = Boolean(binding.value)
  },
})

app.mount('#app')
