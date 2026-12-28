import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { resolve } from 'path'

const backendUrl = process.env.VITE_DEV_PROXY_TARGET || 'http://127.0.0.1:8765'

// 开发服务器与预览服务器共用代理规则（含 SSE /api/events），让浏览器同源访问后端接口与 Cookie。
const proxy = {
  '/api': {
    target: backendUrl,
    changeOrigin: true,
  },
}

export default defineConfig({
  plugins: [vue()],
  build: {
    chunkSizeWarningLimit: 600,
  },
  resolve: {
    alias: {
      '@': resolve(import.meta.dirname, 'src'),
    },
  },
  server: {
    port: 5173,
    proxy,
  },
  preview: {
    port: 5173,
    proxy,
  },
})
