import { useEffect, useRef, useState } from 'react'
import { ArrowUp, Square, Trash2, RefreshCw } from 'lucide-react'
import { checkBackendHealth, streamChat } from './api/chat'

const SAMPLE_PROMPTS = [
  '用通俗的例子解释什么是 SSE 流式输出',
  '同步接口和异步接口有什么区别？',
  '给我写一段 Python 列表推导式的实用示例',
]

export default function App() {
  // 1. React 核心概念：useState 管理页面数据，数据一变页面自动重绘
  const [messages, setMessages] = useState([])
  const [input, setInput] = useState('')
  const [isStreaming, setIsStreaming] = useState(false)
  const [backendInfo, setBackendInfo] = useState({
    status: 'checking', // 'checking' | 'ok' | 'no_key' | 'offline'
    model: '',
  })

  // 2. useRef 保存“不需要触发界面重绘”的引用：滚动锚点 & 中断请求控制器
  const bottomRef = useRef(null)
  const abortControllerRef = useRef(null)

  const refreshHealth = async () => {
    setBackendInfo((prev) => ({ ...prev, status: 'checking' }))
    try {
      const data = await checkBackendHealth()
      setBackendInfo({
        status: data.key_configured ? 'ok' : 'no_key',
        model: data.model || 'deepseek-chat',
      })
    } catch {
      setBackendInfo({ status: 'offline', model: '' })
    }
  }

  // 页面首次加载时检查一次后端状态
  useEffect(() => {
    refreshHealth()
  }, [])

  // 每当消息内容更新时，自动滚动到最新一条消息底部
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages])

  const handleSend = async (overrideText) => {
    const text = (overrideText ?? input).trim()
    if (!text || isStreaming) return

    const userId = `u-${Date.now()}`
    const assistantId = `a-${Date.now() + 1}`

    // 先把用户消息和一条空的 AI 占位消息加入列表，界面立刻响应
    setMessages((prev) => [
      ...prev,
      { id: userId, role: 'user', content: text },
      { id: assistantId, role: 'assistant', content: '', streaming: true },
    ])
    setInput('')
    setIsStreaming(true)

    const controller = new AbortController()
    abortControllerRef.current = controller

    try {
      await streamChat({
        message: text,
        signal: controller.signal,
        onChunk: (chunk) => {
          // React 状态必须“不可变更新”：返回新数组和新对象，React 才会触发局部重绘
          setMessages((prev) =>
            prev.map((msg) =>
              msg.id === assistantId
                ? { ...msg, content: msg.content + chunk }
                : msg,
            ),
          )
        },
      })
    } catch (err) {
      if (err.name === 'AbortError') {
        // 主动停止时，如果一个字都还没吐出来，避免留下空白气泡
        setMessages((prev) =>
          prev.map((msg) =>
            msg.id === assistantId && !msg.content
              ? { ...msg, content: '已停止生成', isAborted: true }
              : msg,
          ),
        )
      } else {
        setMessages((prev) =>
          prev.map((msg) =>
            msg.id === assistantId
              ? {
                  ...msg,
                  content: msg.content || `出错了：${err.message}`,
                  isError: true,
                }
              : msg,
          ),
        )
      }
    } finally {
      // 无论成功、报错还是手动停止，都要关闭流式光标与加载状态
      setMessages((prev) =>
        prev.map((msg) =>
          msg.id === assistantId ? { ...msg, streaming: false } : msg,
        ),
      )
      setIsStreaming(false)
      abortControllerRef.current = null
    }
  }

  const handleStop = () => {
    abortControllerRef.current?.abort()
  }

  const handleClear = () => {
    if (isStreaming) handleStop()
    setMessages([])
  }

  const handleKeyDown = (e) => {
    // 回车发送，Shift + 回车换行；isComposing 避免中文输入法选词回车误触发发送
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault()
      handleSend()
    }
  }

  const statusBadge = {
    checking: { dot: 'bg-amber-400', text: '检测后端中...' },
    ok: { dot: 'bg-emerald-500', text: `已连接 · ${backendInfo.model}` },
    no_key: { dot: 'bg-amber-500', text: '后端在线，但未配置 Key' },
    offline: { dot: 'bg-rose-500', text: '后端未启动 (8000)' },
  }[backendInfo.status]

  return (
    <div className="flex h-screen flex-col bg-[#F8F7F4] text-[#1C1B18]">
      {/* 顶部栏 */}
      <header className="border-b border-[#E7E4DC] bg-[#F8F7F4]/90 backdrop-blur">
        <div className="mx-auto flex max-w-3xl items-center justify-between px-4 py-3">
          <div className="flex items-center gap-3">
            <h1 className="text-base font-semibold tracking-tight">
              AI 知识助手
            </h1>
            <span className="rounded-full border border-[#E2DFD7] bg-white px-2 py-0.5 text-xs text-[#6B675E]">
              阶段 1 · 流式对话
            </span>
          </div>

          <div className="flex items-center gap-3">
            <button
              onClick={refreshHealth}
              title="点击重新检测后端连接"
              className="flex items-center gap-1.5 rounded-full border border-[#E2DFD7] bg-white px-2.5 py-1 text-xs text-[#57534A] transition hover:border-[#CBC6BA]"
            >
              <span className={`h-2 w-2 rounded-full ${statusBadge.dot}`} />
              <span>{statusBadge.text}</span>
              <RefreshCw className="h-3 w-3 text-[#8C877D]" />
            </button>

            {messages.length > 0 && (
              <button
                onClick={handleClear}
                title="清空当前对话"
                className="flex items-center gap-1 rounded-lg px-2 py-1 text-xs text-[#6B675E] transition hover:bg-[#ECEAE3] hover:text-[#1C1B18]"
              >
                <Trash2 className="h-3.5 w-3.5" />
                <span>清空</span>
              </button>
            )}
          </div>
        </div>
      </header>

      {/* 对话内容区 */}
      <main className="flex-1 overflow-y-auto px-4 py-6">
        <div className="mx-auto flex max-w-3xl flex-col gap-5">
          {messages.length === 0 ? (
            <div className="mt-16 flex flex-col items-center text-center">
              <h2 className="text-2xl font-semibold tracking-tight text-[#1C1B18]">
                你的第一个 AI 全栈聊天室
              </h2>
              <p className="mt-2 max-w-md text-sm leading-relaxed text-[#6B675E]">
                前端 React 发送请求 → 后端 FastAPI 安全代理调用 DeepSeek →
                通过 SSE 逐字流式推送到页面。
              </p>

              <div className="mt-8 grid w-full max-w-xl gap-2.5 sm:grid-cols-3">
                {SAMPLE_PROMPTS.map((prompt) => (
                  <button
                    key={prompt}
                    onClick={() => handleSend(prompt)}
                    className="rounded-xl border border-[#E5E2DA] bg-white p-3.5 text-left text-xs leading-relaxed text-[#44413A] transition hover:border-[#BDB8AC] hover:shadow-xs"
                  >
                    {prompt}
                  </button>
                ))}
              </div>
            </div>
          ) : (
            messages.map((msg) => (
              <div
                key={msg.id}
                className={`flex ${
                  msg.role === 'user' ? 'justify-end' : 'justify-start'
                }`}
              >
                <div
                  className={`max-w-[85%] rounded-2xl px-4 py-3 text-sm leading-7 whitespace-pre-wrap break-words ${
                    msg.role === 'user'
                      ? 'bg-[#1C1B18] text-[#F8F7F4]'
                      : msg.isError
                        ? 'border border-rose-200 bg-rose-50 text-rose-800'
                        : msg.isAborted
                          ? 'border border-[#E7E4DC] bg-[#F3F1EB] text-[#8C877D] italic'
                          : 'border border-[#E7E4DC] bg-white text-[#1C1B18]'
                  }`}
                >
                  {msg.content}
                  {msg.streaming && <span className="typing-cursor" />}
                </div>
              </div>
            ))
          )}
          <div ref={bottomRef} />
        </div>
      </main>

      {/* 底部输入框 */}
      <footer className="border-t border-[#E7E4DC] bg-[#F8F7F4] px-4 py-4">
        <div className="mx-auto max-w-3xl">
          <div className="flex items-end gap-2 rounded-2xl border border-[#DCD8CE] bg-white p-2 shadow-xs focus-within:border-[#8C877D]">
            <textarea
              rows={1}
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={handleKeyDown}
              placeholder="输入问题，按 Enter 发送，Shift + Enter 换行..."
              className="max-h-36 flex-1 resize-none bg-transparent px-2.5 py-2 text-sm text-[#1C1B18] placeholder-[#9B968C] focus:outline-none"
            />
            {isStreaming ? (
              <button
                onClick={handleStop}
                title="停止生成"
                className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-rose-600 text-white transition hover:bg-rose-700"
              >
                <Square className="h-3.5 w-3.5 fill-current" />
              </button>
            ) : (
              <button
                onClick={() => handleSend()}
                disabled={!input.trim()}
                title="发送消息"
                className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-[#1C1B18] text-white transition hover:bg-[#35332E] disabled:cursor-not-allowed disabled:bg-[#D5D1C8]"
              >
                <ArrowUp className="h-4 w-4" />
              </button>
            )}
          </div>
          <p className="mt-2 text-center text-[11px] text-[#8C877D]">
            阶段 1 暂未接入数据库与多轮记忆，刷新页面会清空对话（将在阶段 2 攻克）
          </p>
        </div>
      </footer>
    </div>
  )
}
