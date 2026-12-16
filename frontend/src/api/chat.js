/**
 * 后端接口封装层：把所有与 FastAPI 通信的逻辑集中在这里，页面组件只管展示。
 */

const API_BASE = 'http://127.0.0.1:8000'

/**
 * 检查后端是否在线以及 API Key 是否配置。
 * 注意：fetch 和 res.json() 都会返回 Promise，必须配合 async / await 使用（对应摸底第 2 题）。
 */
export async function checkBackendHealth() {
  const res = await fetch(`${API_BASE}/api/health`)
  if (!res.ok) {
    throw new Error(`后端响应异常（状态码 ${res.status}）`)
  }
  return await res.json()
}

/**
 * 向后端发起 SSE 流式聊天请求，并逐字把新内容通过 onChunk 回调交给前端页面。
 *
 * @param {object} params
 * @param {string} params.message - 用户输入的问题
 * @param {(chunk: string) => void} params.onChunk - 每收到一小段新文字时触发的回调
 * @param {AbortSignal} [params.signal] - 用于点击“停止生成”时主动断开连接
 */
export async function streamChat({ message, onChunk, signal }) {
  const res = await fetch(`${API_BASE}/api/chat`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ message }),
    signal,
  })

  // 如果后端直接返回 4xx / 5xx（比如 Key 未配置），先解析具体报错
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

  // 读取流式响应体：像接水龙头一样，一点一点读取字节流并解码成 UTF-8 中文文本
  const reader = res.body.getReader()
  const decoder = new TextDecoder('utf-8')

  // 缓冲区：网络传输可能把一条完整 SSE 消息截成两半，用 buffer 先攒着再按 \n\n 切分
  let buffer = ''

  while (true) {
    const { value, done } = await reader.read()
    if (done) break

    // stream: true 防止一个多字节中文字符刚好被截断时出现乱码
    buffer += decoder.decode(value, { stream: true })

    // SSE 协议以两个换行符 "\n\n" 作为每条消息的分隔符
    const events = buffer.split('\n\n')
    // 最后一段可能还不完整，留到下一次拼接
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
      if (parsed.content) {
        onChunk(parsed.content)
      }
    }
  }
}
