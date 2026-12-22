/**
 * 后端接口封装层（阶段 4：同源相对路径 + JWT 自动鉴权 + 401 失效自动登出 + Token 用量回调）。
 */

const API_BASE = import.meta.env.VITE_API_BASE || ''
const TOKEN_STORAGE_KEY = 'ai_assistant_token'

let unauthorizedCallback = null

export function setUnauthorizedHandler(handler) {
  unauthorizedCallback = handler
}

export function getStoredToken() {
  return localStorage.getItem(TOKEN_STORAGE_KEY) || ''
}

export function setStoredToken(token) {
  if (token) {
    localStorage.setItem(TOKEN_STORAGE_KEY, token)
  }
}

export function clearStoredToken() {
  localStorage.removeItem(TOKEN_STORAGE_KEY)
}

/** 统一解析后端错误提示，遇到 401 自动触发登出回调 */
async function handleErrorResponse(res, fallbackPrefix) {
  let detail = `${fallbackPrefix}（状态码 ${res.status}）`
  try {
    const errData = await res.json()
    if (errData?.detail) detail = errData.detail
  } catch {
    // 保留默认提示
  }

  if (res.status === 401) {
    clearStoredToken()
    unauthorizedCallback?.(detail)
  }
  throw new Error(detail)
}

/** 统一携带 Authorization: Bearer <token> 的请求封装 */
async function authFetch(path, options = {}) {
  const token = getStoredToken()
  const headers = new Headers(options.headers || {})
  if (token) {
    headers.set('Authorization', `Bearer ${token}`)
  }
  return fetch(`${API_BASE}${path}`, {
    ...options,
    headers,
  })
}

/** 检查后端状态、DeepSeek Key 与 Gemini Embedding Key 配置状态（匿名可调） */
export async function checkBackendHealth() {
  const res = await fetch(`${API_BASE}/api/health`)
  if (!res.ok) {
    throw new Error(`后端响应异常（状态码 ${res.status}）`)
  }
  return await res.json()
}

// ==================== 多用户认证 API（阶段 4 新增） ====================

export async function registerUser(username, password) {
  const res = await fetch(`${API_BASE}/api/auth/register`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username, password }),
  })
  if (!res.ok) {
    let detail = `注册失败（状态码 ${res.status}）`
    try {
      const errData = await res.json()
      if (errData?.detail) detail = errData.detail
    } catch {
      // ignore
    }
    throw new Error(detail)
  }
  return await res.json()
}

export async function loginUser(username, password) {
  const res = await fetch(`${API_BASE}/api/auth/login`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username, password }),
  })
  if (!res.ok) {
    let detail = `登录失败（状态码 ${res.status}）`
    try {
      const errData = await res.json()
      if (errData?.detail) detail = errData.detail
    } catch {
      // ignore
    }
    throw new Error(detail)
  }
  return await res.json()
}

export async function fetchCurrentUser() {
  const res = await authFetch('/api/auth/me')
  if (!res.ok) {
    await handleErrorResponse(res, '登录态校验失败')
  }
  return await res.json()
}

// ==================== 会话管理 API ====================

export async function fetchSessions(query = '') {
  const cleaned = query.trim()
  const path = cleaned
    ? `/api/sessions?q=${encodeURIComponent(cleaned)}`
    : '/api/sessions'
  const res = await authFetch(path)
  if (!res.ok) {
    await handleErrorResponse(res, '获取会话列表失败')
  }
  const data = await res.json()
  return data.sessions || []
}

export async function fetchSessionMessages(sessionId) {
  const res = await authFetch(`/api/sessions/${sessionId}/messages`)
  if (!res.ok) {
    await handleErrorResponse(res, '获取历史消息失败')
  }
  return await res.json()
}

export async function deleteSession(sessionId) {
  const res = await authFetch(`/api/sessions/${sessionId}`, {
    method: 'DELETE',
  })
  if (!res.ok) {
    await handleErrorResponse(res, '删除会话失败')
  }
  return await res.json()
}

// ==================== 知识库文档 API ====================

export async function fetchDocuments() {
  const res = await authFetch('/api/documents')
  if (!res.ok) {
    await handleErrorResponse(res, '获取知识库列表失败')
  }
  const data = await res.json()
  return data.documents || []
}

/** 上传 .txt / .md / .pdf 文档到后端解析、切块并生成向量 */
export async function uploadDocument(file) {
  const formData = new FormData()
  formData.append('file', file)

  // 注意：使用 FormData 上传文件时不要手动设置 Content-Type，浏览器会自动附带 boundary
  const res = await authFetch('/api/documents', {
    method: 'POST',
    body: formData,
  })
  if (!res.ok) {
    await handleErrorResponse(res, '上传失败')
  }
  return await res.json()
}

export async function deleteDocument(docId) {
  const res = await authFetch(`/api/documents/${docId}`, {
    method: 'DELETE',
  })
  if (!res.ok) {
    await handleErrorResponse(res, '删除文档失败')
  }
  return await res.json()
}

export async function submitApprovalDecision(approvalId, approved, reason = '') {
  const res = await authFetch(`/api/approvals/${approvalId}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ approved: Boolean(approved), reason }),
  })
  if (!res.ok) {
    await handleErrorResponse(res, '提交审批决定失败')
  }
  return await res.json()
}

// ==================== 流式多轮对话 + Agentic RAG + Trace + 审批 ====================

export async function streamChat({
  sessionId,
  message,
  mode = 'fast',
  onSession,
  onToolEvent,
  onApprovalRequest,
  onApprovalResult,
  onTrace,
  onSources,
  onUsage,
  onChunk,
  signal,
}) {
  const res = await authFetch('/api/chat', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      session_id: sessionId || null,
      message,
      mode,
    }),
    signal,
  })

  if (!res.ok) {
    await handleErrorResponse(res, '请求失败')
  }

  const reader = res.body.getReader()
  const decoder = new TextDecoder('utf-8')
  let buffer = ''

  while (true) {
    const { value, done } = await reader.read()
    if (done) break

    buffer += decoder.decode(value, { stream: true })
    const events = buffer.split('\n\n')
    buffer = events.pop() || ''

    for (const event of events) {
      const line = event.trim()
      if (!line.startsWith('data: ')) continue

      const dataStr = line.slice(6).trim()
      if (dataStr === '[DONE]') {
        return
      }

      const parsed = JSON.parse(dataStr)
      if (parsed.error) {
        throw new Error(parsed.error)
      }
      if (parsed.session) {
        onSession?.(parsed.session)
      }
      if (parsed.tool_event) {
        onToolEvent?.(parsed.tool_event)
      }
      if (parsed.approval_request) {
        onApprovalRequest?.(parsed.approval_request)
      }
      if (parsed.approval_result) {
        onApprovalResult?.(parsed.approval_result)
      }
      if (parsed.trace) {
        onTrace?.(parsed.trace)
      }
      if (parsed.sources) {
        onSources?.(parsed.sources)
      }
      if (parsed.usage) {
        onUsage?.(parsed.usage, parsed.turn_usage || null)
      }
      if (parsed.content) {
        onChunk(parsed.content)
      }
    }
  }
}
