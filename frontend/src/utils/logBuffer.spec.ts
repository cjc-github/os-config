import { describe, expect, it } from 'vitest'
import { LogBuffer } from '@/utils/logBuffer'

describe('LogBuffer', () => {
  it('按工具分组并以 textContent 写入日志，支持过滤与高亮定位', () => {
    const root = document.createElement('div')
    document.body.appendChild(root)
    const buf = new LogBuffer(root)

    buf.appendLog('[INFO] [git] <b>Cloning</b>', '', 'git', false)
    buf.appendLog('[ERROR] [curl] Timeout', '', 'curl', false)
    buf.appendLog('plain line without tag', '', undefined, false)

    // XSS 字符串只作为文本节点，不会解析出 <b> 元素
    expect(root.querySelector('b')).toBeNull()
    expect(root.querySelectorAll('.log-line')).toHaveLength(3)
    expect(root.querySelectorAll('.log-group')).toHaveLength(3)
    expect(buf.collectLines()).toHaveLength(3)

    buf.setFilter('error')
    const curlGroup = root.querySelector('.log-group[data-tool="curl"]') as HTMLDetailsElement
    const gitGroup = root.querySelector('.log-group[data-tool="git"]') as HTMLDetailsElement
    expect(curlGroup.hidden).toBe(false)
    expect(gitGroup.hidden).toBe(true)
    expect(curlGroup.querySelector('.log-group-count')?.textContent).toBe('1/1')

    // 高亮会清空过滤并展开分组
    const first = buf.highlight('curl')
    expect(first?.classList.contains('highlight')).toBe(true)
    expect(gitGroup.hidden).toBe(false)
    expect(buf.collectLines()).toHaveLength(3)

    buf.clear()
    expect(root.childNodes).toHaveLength(0)
    expect(buf.collectLines()).toEqual([])
  })

  it('loadPlainLog 按行识别工具分组并回到顶部', () => {
    const root = document.createElement('div')
    document.body.appendChild(root)
    const buf = new LogBuffer(root)
    buf.loadPlainLog('[INFO] [git] a\n[WARN] [git] b\n[OK] [curl] c\n')
    expect(root.querySelector('.log-group[data-tool="git"] .log-group-count')?.textContent).toBe('2')
    expect(buf.collectLines()).toHaveLength(3)
  })
})
