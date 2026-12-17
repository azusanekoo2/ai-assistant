/**
 * 后端接口封装层（阶段 3：新增知识库文档上传/查询/删除，流式接口支持 tool_event 与 sources）。
 */

const API_BASE = 'http://127.0.0.1:8000'

/** 检查后端状态、DeepSeek Key 与 Gemini Embedding Key 配置状态 */
export async function checkBackendHealth() {
  const res = await fetch(`${API_BASE}/api/health`)
  if (!res.ok) {
    throw new Error(`后端响应异常（状态码 ${res.status}）`)
  }
  return await res.json()
}

// ==================== 会话管理 API ====================

export async function fetchSessions() {
  const res = await fetch(`${API_BASE}/api/sessions`)
  if (!res.ok) {
    throw new Error(`获取会话列表失败（状态码 ${res.status}）`)
  }
  const data = await res.json()
  return data.sessions || []
}

export async function fetchSessionMessages(sessionId) {
  const res = await fetch(`${API_BASE}/api/sessions/${sessionId}/messages`)
  if (!res.ok) {
    throw new Error(`获取历史消息失败（状态码 ${res.status}）`)
  }
  return await res.json()
}

export async function deleteSession(sessionId) {
  const res = await fetch(`${API_BASE}/api/sessions/${sessionId}`, {
    method: 'DELETE',
  })
  if (!res.ok) {
    throw new Error(`删除会话失败（状态码 ${res.status}）`)
  }
  return await res.json()
}

// ==================== 知识库文档 API（阶段 3 新增） ====================

export async function fetchDocuments() {
  const res = await fetch(`${API_BASE}/api/documents`)
  if (!res.ok) {
    throw new Error(`获取知识库列表失败（状态码 ${res.status}）`)
  }
  const data = await res.json()
  return data.documents || []
}

/** 上传 .txt / .md / .pdf 文档到后端解析、切块并生成向量 */
export async function uploadDocument(file) {
  const formData = new FormData()
  formData.append('file', file)

  // 注意：使用 FormData 上传文件时不要手动设置 Content-Type，浏览器会自动附带 boundary
  const res = await fetch(`${API_BASE}/api/documents`, {
    method: 'POST',
    body: formData,
  })
  if (!res.ok) {
    let detail = `上传失败（状态码 ${res.status}）`
    try {
      const errData = await res.json()
      if (errData.detail) detail = errData.detail
    } catch {
      // 保留默认报错
    }
    throw new Error(detail)
  }
  return await res.json()
}

export async function deleteDocument(docId) {
  const res = await fetch(`${API_BASE}/api/documents/${docId}`, {
    method: 'DELETE',
  })
  if (!res.ok) {
    throw new Error(`删除文档失败（状态码 ${res.status}）`)
  }
  return await res.json()
}

// ==================== 流式多轮对话 + Agentic RAG ====================

export async function streamChat({
  sessionId,
  message,
  onSession,
  onToolEvent,
  onSources,
  onChunk,
  signal,
}) {
  const res = await fetch(`${API_BASE}/api/chat`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      session_id: sessionId || null,
      message,
    }),
    signal,
  })

  if (!res.ok) {
    let detail = `请求失败（状态码 ${res.status}）`
    try {
      const errData = await res.json()
      if (errData.detail) detail = errData.detail
    } catch {
      // 保留默认报错
    }
    throw new Error(detail)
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
      if (parsed.sources) {
        onSources?.(parsed.sources)
      }
      if (parsed.content) {
        onChunk(parsed.content)
      }
    }
  }
}
