type ToastHandler = (message: string, kind?: string) => void

let toastHandler: ToastHandler = () => {}
let bootstrapToken = ''

export function setToastHandler(fn: ToastHandler) {
  toastHandler = fn
}

export function setBootstrapToken(token: string) {
  bootstrapToken = token || ''
}

export function toast(message: string, kind = 'info') {
  toastHandler(message, kind)
}

export function stripTokenFromUrl() {
  const url = new URL(window.location.href)
  if (url.searchParams.has('token')) {
    url.searchParams.delete('token')
    const query = url.searchParams.toString()
    window.history.replaceState(null, '', url.pathname + (query ? `?${query}` : '') + url.hash)
  }
}

export async function apiFetch<T = any>(method: string, path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = {}
  if (bootstrapToken) headers['X-UI-Token'] = bootstrapToken
  const opts: RequestInit = { method, headers, credentials: 'same-origin' }
  if (body !== undefined) {
    headers['Content-Type'] = 'application/json'
    opts.body = JSON.stringify(body)
  }
  let res: Response
  try {
    res = await fetch(path, opts)
  } catch (err) {
    toast('无法连接本机服务，请确认后端服务仍在运行', 'error')
    throw err
  }
  if (res.status === 401) {
    toast('请通过启动脚本输出的带 token 链接打开页面', 'error')
    throw new Error('unauthorized')
  }
  let data: any = null
  try {
    data = await res.json()
  } catch (err) {
    data = null
  }
  if (!res.ok) {
    const message = data && data.error ? data.error : `HTTP ${res.status}`
    toast(message, 'error')
    throw new Error(message)
  }
  return data as T
}
