/**
 * 后端接口封装层（阶段 2：新增会话 CRUD 接口，流式接口支持 sessionId 与自动同步标题）。
 */

const API_BASE = 'http://127.0.0.1:8000'

/** 检查后端是否在线以及 API Key 是否配置 */
export async function checkBackendHealth() {
  const res = await fetch(`${API_BASE}/api/health`)
  if (!res.ok) {
    throw new Error(`后端响应异常（状态码 ${res.status}）`)
  }
  return await res.json()
}

/** 获取左侧栏历史会话列表（按最近活跃时间倒序） */
export async function fetchSessions() {
  const res = await fetch(`${API_BASE}/api/sessions`)
  if (!res.ok) {
    throw new Error(`获取会话列表失败（状态码 ${res.status}）`)
  }
  const data = await res.json()
  return data.sessions || []
}

/** 加载指定会话的全部历史消息 */
export async function fetchSessionMessages(sessionId) {
  const res = await fetch(`${API_BASE}/api/sessions/${sessionId}/messages`)
  if (!res.ok) {
    throw new Error(`获取历史消息失败（状态码 ${res.status}）`)
  }
  return await res.json()
}

/** 删除指定会话及其全部消息 */
export async function deleteSession(sessionId) {
  const res = await fetch(`${API_BASE}/api/sessions/${sessionId}`, {
    method: 'DELETE',
  })
  if (!res.ok) {
    throw new Error(`删除会话失败（状态码 ${res.status}）`)
  }
  return await res.json()
}

/**
 * 向后端发起带多轮记忆的 SSE 流式聊天请求。
 *
 * @param {object} params
 * @param {string | null} params.sessionId - 当前会话 ID（为 null 时后端会自动创建新会话）
 * @param {string} params.message - 用户输入的问题
 * @param {(session: object) => void} [params.onSession] - 收到后端下发的会话元信息时触发
 * @param {(chunk: string) => void} params.onChunk - 每收到一小段新文字时触发
 * @param {AbortSignal} [params.signal] - 用于点击“停止生成”时主动断开连接
 */
export async function streamChat({
  sessionId,
  message,
  onSession,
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
      // 响应体不是 JSON 时保留默认错误文案
    }
    throw new Error(detail)
  }

  // 以下为标准 SSE 字节流解析模板（水管工样板，理解意图即可）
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
      if (parsed.content) {
        onChunk(parsed.content)
      }
    }
  }
}
