import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import App from '@/App.vue'
import { useCatalogStore } from '@/stores/catalog'
import { useRunStore } from '@/stores/run'

const CATALOG = {
  catalog: [
    { id: 'git', desc: 'Git', group: 'core' },
    { id: 'claude', desc: 'Claude Code', group: 'ai' },
  ],
  profiles: [
    { name: 'default', desc: '默认', tools: ['git'] },
    { name: 'mine', desc: '自定义', tools: ['claude'], custom: true },
  ],
  param_groups: [
    {
      id: 'ai-ver',
      title: 'AI 版本',
      tools: ['claude'],
      fields: [
        { key: 'CLAUDE_VERSION', label: 'Claude 版本', default: '1.0.0', placeholder: '1.0.0', allow_latest: true },
        { key: 'TOKEN', label: 'Token', secret: true },
      ],
    },
  ],
}

function mockFetch(extra?: (method: string, url: string, body?: any) => any) {
  return vi.fn(async (url: string, opts?: RequestInit) => {
    const method = (opts?.method || 'GET').toUpperCase()
    const body = opts?.body ? JSON.parse(String(opts.body)) : undefined
    let payload: any = {}
    if (url.startsWith('/api/catalog')) payload = CATALOG
    else if (url.startsWith('/api/state')) {
      payload = { selection: { tools: ['git'], verb: 'install' }, defaults: { CLAUDE_VERSION: '1.0.0' }, params: {}, secrets: {} }
    } else if (url.startsWith('/api/plan')) {
      payload = { items: body.pick.map((id: string) => ({ id, selected: true, required_by: [] })).concat([{ id: 'curl', selected: false, required_by: ['git'] }]) }
    } else if (url.startsWith('/api/installed')) payload = { entries: [], catalog_tools: [] }
    else if (url.startsWith('/api/history')) payload = []
    else if (url.startsWith('/api/sudo/check')) payload = { platform: 'posix', sudo: true, available: true }
    else if (url.startsWith('/api/versions/latest')) payload = { items: [{ key: 'CLAUDE_VERSION', latest: '2.5.0' }] }
    else if (url.startsWith('/api/lists') && method === 'POST') payload = { list: body }
    else if (url.startsWith('/api/lists') && method === 'PUT') payload = { list: { ...body, name: url.split('/').pop() } }
    else if (url.startsWith('/api/lists') && method === 'DELETE') payload = { ok: true }
    if (extra) {
      const custom = extra(method, url, body)
      if (custom !== undefined) payload = custom
    }
    return {
      ok: true,
      status: 200,
      json: async () => payload,
    } as Response
  })
}

describe('App 集成交互', () => {
  beforeEach(() => {
    window.history.replaceState(null, '', '/?token=abc123')
    document.body.innerHTML = '<div id="app"></div>'
    class FakeEventSource {
      static CONNECTING = 0
      static OPEN = 1
      static CLOSED = 2
      onerror: (() => void) | null = null
      addEventListener() {}
      close() {}
    }
    vi.stubGlobal('EventSource', FakeEventSource)
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('bootstrap 换取 Cookie 后去掉 URL token，支持 latest 切换与依赖计划条', async () => {
    const fetchMock = mockFetch()
    vi.stubGlobal('fetch', fetchMock)

    const wrapper = mount(App, {
      attachTo: document.body,
      global: {
        plugins: [createPinia()],
        directives: {
          indeterminate: {
            mounted(el: HTMLInputElement, binding) { el.indeterminate = Boolean(binding.value) },
            updated(el: HTMLInputElement, binding) { el.indeterminate = Boolean(binding.value) },
          },
        },
      },
    })
    await flushPromises()

    expect(window.location.search).not.toContain('token=')
    const firstUrl = String(fetchMock.mock.calls[0][0])
    expect(firstUrl).toContain('token=abc123')
    expect(document.getElementById('preset')).toBeTruthy()
    expect((document.getElementById('preset') as HTMLSelectElement).value).toBe('default')
    expect(document.querySelectorAll('#tool-list .tool-row.is-selected')).toHaveLength(1)
    await new Promise((resolve) => setTimeout(resolve, 20))
    await flushPromises()
    expect(document.getElementById('dep-banner')?.textContent).toContain('依赖引入 1 项')

    // 选中带版本参数的工具，出现「获取最新版本」按钮
    catalogSelectClaude()
    await flushPromises()
    expect((document.getElementById('fetch-versions-btn') as HTMLElement).hidden).toBe(false)

    // 切到「最新版本」输入框禁用且值为 latest，再切回指定版本恢复先前值
    const store = useCatalogStore()
    store.params['CLAUDE_VERSION'] = '2.1.0'
    await wrapper.vm.$nextTick()
    const latestBtn = Array.from(document.querySelectorAll('.version-switch .seg-btn')).find((b) => b.textContent === '最新版本') as HTMLButtonElement
    latestBtn.click()
    await flushPromises()
    const input = document.getElementById('param-CLAUDE_VERSION') as HTMLInputElement
    expect(input.value).toBe('latest')
    expect(input.disabled).toBe(true)

    const pinBtn = Array.from(document.querySelectorAll('.version-switch .seg-btn')).find((b) => b.textContent === '指定版本') as HTMLButtonElement
    pinBtn.click()
    await flushPromises()
    expect(input.value).toBe('2.1.0')
    expect(input.disabled).toBe(false)

    // 获取最新版本并填入
    ;(document.getElementById('fetch-versions-btn') as HTMLButtonElement).click()
    await flushPromises()
    const fillBtn = Array.from(document.querySelectorAll('.version-latest-row button')).find((b) => b.textContent?.includes('填入 2.5.0')) as HTMLButtonElement
    expect(fillBtn).toBeTruthy()
    fillBtn.click()
    await flushPromises()
    expect(input.value).toBe('2.5.0')
    wrapper.unmount()
  })

  it('自定义清单弹窗支持保存新清单、二次确认删除与卸载确认弹窗', async () => {
    const fetchMock = mockFetch()
    vi.stubGlobal('fetch', fetchMock)

    const pinia = createPinia()
    const wrapper = mount(App, {
      attachTo: document.body,
      global: {
        plugins: [pinia],
        directives: {
          indeterminate: {
            mounted(el: HTMLInputElement, binding) { el.indeterminate = Boolean(binding.value) },
            updated(el: HTMLInputElement, binding) { el.indeterminate = Boolean(binding.value) },
          },
        },
      },
    })
    await flushPromises()

    const catalog = useCatalogStore(pinia)
    const run = useRunStore(pinia)
    // 弹窗渲染在 body 下，通过 document 查询
    ;(document.getElementById('manage-lists-btn') as HTMLButtonElement).click()
    await flushPromises()
    expect((document.getElementById('list-modal') as HTMLElement).hidden).toBe(false)

    ;(document.getElementById('list-name') as HTMLInputElement).value = '测试清单'
    await (document.getElementById('list-name') as HTMLInputElement).dispatchEvent(new Event('input'))
    ;(document.getElementById('list-save-btn') as HTMLButtonElement).click()
    await flushPromises()
    const postListCall = fetchMock.mock.calls.find((c) => c[0] === '/api/lists' && (c[1] as RequestInit)?.method === 'POST')
    expect(postListCall).toBeTruthy()

    // 删除二次确认：第一次点击只改文案
    ;(document.getElementById('list-name') as HTMLInputElement).value = 'mine'
    ;(document.getElementById('list-name') as HTMLInputElement).dispatchEvent(new Event('input'))
    // 选中已有自定义清单
    catalog.preset = 'mine'
    uiOpenAgain()
    await flushPromises()

    const delBtn = document.getElementById('list-delete-btn') as HTMLButtonElement
    delBtn.click()
    await flushPromises()
    expect(delBtn.textContent).toBe('再点一次确认删除')
    expect(fetchMock.mock.calls.some((c) => String(c[0]).startsWith('/api/lists/') && (c[1] as RequestInit)?.method === 'DELETE')).toBe(false)
    delBtn.click()
    await flushPromises()
    expect(fetchMock.mock.calls.some((c) => String(c[0]) === '/api/lists/mine' && (c[1] as RequestInit)?.method === 'DELETE')).toBe(true)

    // 卸载动词触发确认弹窗，确认后才调用 /api/run
    run.verb = 'remove'
    catalog.selection = ['git']
    run.requestRunButton()
    await flushPromises()
    expect((document.getElementById('confirm-modal') as HTMLElement).hidden).toBe(false)
    expect(document.getElementById('confirm-text')?.textContent).toContain('将卸载 1 项：git')
    ;(document.getElementById('confirm-ok') as HTMLButtonElement).click()
    await flushPromises()
    expect(fetchMock.mock.calls.some((c) => c[0] === '/api/run')).toBe(true)

    wrapper.unmount()
  })

  function catalogSelectClaude() {
    const store = useCatalogStore()
    store.toggleTool('claude', true)
  }

  function uiOpenAgain() {
    // 直接选择弹窗内对应项
    const items = Array.from(document.querySelectorAll('#list-items .list-item')) as HTMLButtonElement[]
    const target = items.find((el) => el.textContent?.includes('mine'))
    target?.click()
  }
})
