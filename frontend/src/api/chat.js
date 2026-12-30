import { authBlob, authFetch, authJson, identitySignal, privateQuery, publicJson } from './http.js'

export const checkBackendHealth = () => publicJson('/api/health', '后端响应异常', { cache: 'no-store' })

function authenticate(action, username, password, inviteCode) {
  return publicJson(`/api/auth/${action}`, action === 'login' ? '登录失败' : '注册失败', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username, password, invite_code: inviteCode }),
  })
}

export const registerUser = (name, password, code) => authenticate('register', name, password, code)
export const loginUser = (name, password) => authenticate('login', name, password)
export const fetchCurrentUser = () => authJson('/api/auth/me', '登录态校验失败')

export async function fetchSessions(query = '', signal) {
  const cleaned = query.trim()
  const data = cleaned
    ? await privateQuery('/api/sessions/search', '查找会话失败', { query: cleaned }, signal)
    : await authJson('/api/sessions', '获取会话列表失败', { signal, cache: 'no-store' })
  return data.sessions || []
}

export function fetchSessionMessages(id, signal, { before, around, after } = {}) {
  const params = new URLSearchParams({ limit: '30' })
  if (before) params.set('before_id', before)
  if (around) params.set('around_id', around)
  if (after) params.set('after_id', after)
  return authJson(`/api/sessions/${encodeURIComponent(id)}/messages?${params}`, '获取历史消息失败',
    { signal, cache: 'no-store' })
}

const sessionPath = (id) => `/api/sessions/${encodeURIComponent(id)}`

export const fetchSessionDetails = (id, signal) =>
  authJson(sessionPath(id), '获取对话详情失败', { signal, cache: 'no-store' })

export async function exportSession(id, revision, format, includeSources, signal) {
  const mime = format === 'txt' ? 'text/plain' : format === 'json' ? 'application/json' : null
  if (!mime || !Number.isSafeInteger(revision) || revision < 1) throw new Error('请刷新对话信息')
  const params = new URLSearchParams({ format, revision, include_sources: includeSources === true })
  const file = await authBlob(`${sessionPath(id)}/export?${params}`, '导出对话失败', { signal, cache: 'no-store' })
  if (!file.size || file.type.split(';')[0] !== mime) throw new Error('导出内容无效')
  return file
}

export const editSession = (id, changes, signal) =>
  authJson(sessionPath(id), '更新对话失败', {
    method: 'PATCH', signal, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(changes),
  })

export const deleteSession = (id, revision, signal) => {
  const suffix = revision == null ? '' : `?revision=${encodeURIComponent(revision)}`
  return authJson(sessionPath(id) + suffix, '删除会话失败', { method: 'DELETE', signal })
}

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
  documentFocus,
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
  signal = identitySignal(signal)
  const res = await authFetch('/api/chat', '请求失败', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      session_id: sessionId || null,
      document_ids: documentIds,
      document_focus: documentFocus,
      message,
      mode,
    }),
    signal,
  })

  if (!res.body) throw new Error('对话服务未返回数据，请稍后重试')
  const reader = res.body.getReader()
  const decoder = new TextDecoder('utf-8')
  let buffer = ''
  const cancel = () => reader.cancel().catch(() => {})
  signal.addEventListener('abort', cancel, { once: true })
  try {
    while (true) {
      signal.throwIfAborted()
      const { value, done } = await reader.read()
      signal.throwIfAborted()
      if (done) throw new Error('连接提前中断，请检查网络后重试')

      buffer += decoder.decode(value, { stream: true })
      const events = buffer.split(/\r?\n\r?\n/)
      buffer = events.pop() || ''
      for (const event of events) {
        signal.throwIfAborted()
        const body = event.split(/\r?\n/)
          .filter((line) => line.startsWith('data:'))
          .map((line) => line.slice(5).trimStart()).join('\n').trim()
        if (!body) continue
        if (body === '[DONE]') return

        let parsed
        try {
          parsed = JSON.parse(body)
        } catch {
          throw new Error('收到了不完整的对话数据，请重试')
        }
        if (parsed.error) throw new Error(parsed.error)
        if (parsed.session) onSession?.(parsed.session)
        if (parsed.tool_event) onToolEvent?.(parsed.tool_event)
        if (parsed.approval_request) onApprovalRequest?.(parsed.approval_request)
        if (parsed.approval_result) onApprovalResult?.(parsed.approval_result)
        if (parsed.trace) onTrace?.(parsed.trace)
        if (parsed.sources) onSources?.(parsed.sources)
        if (parsed.usage) onUsage?.(parsed.usage, parsed.turn_usage || null)
        if (parsed.content) onChunk?.(parsed.content)
      }
    }
  } finally {
    signal.removeEventListener('abort', cancel)
    cancel()
    reader.releaseLock()
  }
}
