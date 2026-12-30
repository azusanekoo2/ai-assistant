/** 同一登录周期内的请求共用取消信号，旧响应不能清掉新账号的登录状态。 */
export const API_BASE = import.meta.env?.VITE_API_BASE || ''
export const TOKEN_STORAGE_KEY = 'ai_assistant_token'

let identity = null
let unauthorizedCallback = null

export function setUnauthorizedHandler(handler) {
  unauthorizedCallback = handler
}

export function getStoredToken() {
  return localStorage.getItem(TOKEN_STORAGE_KEY) || ''
}

export function bindIdentity(token) {
  identity?.controller.abort()
  identity = { token, controller: new AbortController() }
  return identity.controller.signal
}

export function setStoredToken(token) {
  if (token) localStorage.setItem(TOKEN_STORAGE_KEY, token)
  else localStorage.removeItem(TOKEN_STORAGE_KEY)
  return bindIdentity(token)
}

export class ApiError extends Error {
  constructor(message, status, data, retryAfter) {
    super(message)
    this.status = status
    this.retryAfter = retryAfter
    if (status === 409 && data?.status === 'pending' && /^[a-f0-9]{32}$/.test(data.upload_id)) {
      this.uploadId = data.upload_id
    }
  }
}

function ensureCurrent(session, signal) {
  signal?.throwIfAborted()
  // 另一标签页可能刚换号，storage 事件尚在排队，或者旧请求已完成但仍在解析正文。
  if (session && (session !== identity || session.token !== getStoredToken())) {
    throw new DOMException('账号已切换', 'AbortError')
  }
}

async function request(path, fallback, options, session) {
  const headers = new Headers(options.headers)
  let { signal } = options
  if (session) {
    ensureCurrent(session, signal)
    headers.set('Authorization', `Bearer ${session.token}`)
    const lifetime = session.controller.signal
    signal = signal ? AbortSignal.any([signal, lifetime]) : lifetime
  }
  const response = await fetch(`${API_BASE}${path}`, { ...options, headers, signal })
  ensureCurrent(session, signal)
  if (response.ok) return response

  const data = await response.json().catch(() => null)
  ensureCurrent(session, signal)
  const message = typeof data?.detail === 'string'
    ? data.detail : `${fallback}（状态码 ${response.status}）`
  if (response.status === 401 && session) {
    setStoredToken('')
    unauthorizedCallback?.(message)
  }
  throw new ApiError(message, response.status, data, response.headers.get('Retry-After'))
}

// 多阶段操作在首次异步处理之前绑定本次登录，防止后续请求借用新凭证。
export function identitySignal(signal) {
  if (!identity?.token) throw new DOMException('请先登录', 'AbortError')
  const session = identity.controller.signal
  return signal ? AbortSignal.any([session, signal]) : session
}

export function authFetch(path, fallback, options = {}) {
  if (!identity?.token) throw new DOMException('请先登录', 'AbortError')
  return request(path, fallback, { cache: 'no-store', ...options }, identity)
}

async function authBody(path, fallback, options, read) {
  const session = identity
  const response = await authFetch(path, fallback, options)
  const data = await read(response)
  ensureCurrent(session, options?.signal)
  return data
}

export const authJson = (path, fallback, options) =>
  authBody(path, fallback, options, (response) => response.json())

export const authBlob = (path, fallback, options) =>
  authBody(path, fallback, options, (response) => response.blob())

// 搜索词不进入 URL 或标准访问日志。失败时禁止回退到携带原文的 GET。
export function privateQuery(path, fallback, body, signal) {
  return authJson(path, fallback, {
    method: 'POST', signal, cache: 'no-store',
    headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  })
}

export async function publicJson(path, fallback, options = {}) {
  const response = await request(path, fallback, options, null)
  return response.json()
}
