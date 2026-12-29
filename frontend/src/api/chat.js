import { authFetch, authJson, publicJson } from './http.js'

export const checkBackendHealth = () => publicJson('/api/health', '后端响应异常')

function authenticate(action, username, password) {
  return publicJson(`/api/auth/${action}`, action === 'login' ? '登录失败' : '注册失败', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username, password }),
  })
}

export const registerUser = (name, password) => authenticate('register', name, password)
export const loginUser = (name, password) => authenticate('login', name, password)
export const fetchCurrentUser = () => authJson('/api/auth/me', '登录态校验失败')

export async function fetchSessions(query = '', signal) {
  const cleaned = query.trim()
  const path = cleaned ? `/api/sessions?q=${encodeURIComponent(cleaned)}` : '/api/sessions'
  const data = await authJson(path, '获取会话列表失败', { signal })
  return data.sessions || []
}

export function fetchSessionMessages(id, signal, beforeId) {
  const params = new URLSearchParams({ limit: '30' })
  if (beforeId) params.set('before_id', beforeId)
  return authJson(`/api/sessions/${encodeURIComponent(id)}/messages?${params}`, '获取历史消息失败',
    { signal, cache: 'no-store' })
}

export const deleteSession = (id) =>
  authJson(`/api/sessions/${encodeURIComponent(id)}`, '删除会话失败', { method: 'DELETE' })

export function submitApprovalDecision(approvalId, approved, reason = '') {
  return authJson(`/api/approvals/${encodeURIComponent(approvalId)}`, '提交审批决定失败', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ approved: Boolean(approved), reason }),
  })
}

// ==================== 流式多轮对话 + Agentic RAG + Trace + 审批 ====================

export async function streamChat({
  sessionId,
  message,
  mode = 'fast',
  documentIds,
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
  const res = await authFetch('/api/chat', '请求失败', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      session_id: sessionId || null,
      document_ids: documentIds,
      message,
      mode,
    }),
    signal,
  })

  const reader = res.body.getReader()
  const decoder = new TextDecoder('utf-8')
  let buffer = ''

  while (true) {
    const { value, done } = await reader.read()
    signal?.throwIfAborted()
    if (done) throw new Error('连接提前中断，请检查网络后重试')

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
