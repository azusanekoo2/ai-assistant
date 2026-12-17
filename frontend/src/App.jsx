import { useEffect, useRef, useState } from 'react'
import {
  ArrowUp,
  MessageSquare,
  PanelLeft,
  Plus,
  RefreshCw,
  Square,
  Trash2,
} from 'lucide-react'
import {
  checkBackendHealth,
  deleteSession,
  fetchSessionMessages,
  fetchSessions,
  streamChat,
} from './api/chat'

const SAMPLE_PROMPTS = [
  '我叫小明，以后叫我小明，并用一句话打个招呼',
  '刚刚我告诉你我叫什么名字？',
  '用白话解释数据库里的“主键”和“外键”',
]

export default function App() {
  // ===== 阶段 2 新增的 2 个核心状态 =====
  const [sessions, setSessions] = useState([]) // 左侧历史会话列表
  const [currentSessionId, setCurrentSessionId] = useState(null) // 当前选中的会话 ID
  const [sidebarOpen, setSidebarOpen] = useState(true) // 左侧栏展开/收起

  // ===== 阶段 1 已熟悉的核心状态 =====
  const [messages, setMessages] = useState([])
  const [input, setInput] = useState('')
  const [isStreaming, setIsStreaming] = useState(false)
  const [backendInfo, setBackendInfo] = useState({
    status: 'checking',
    model: '',
  })

  const bottomRef = useRef(null)
  const abortControllerRef = useRef(null)

  // 将某个会话置顶更新进左侧列表（如果是新建的则插到最前面）
  const upsertSessionToTop = (session) => {
    setSessions((prev) => [
      session,
      ...prev.filter((item) => item.id !== session.id),
    ])
  }

  // 加载指定历史会话的全部聊天记录
  const selectSession = async (sessionId) => {
    if (isStreaming) {
      abortControllerRef.current?.abort()
    }
    setCurrentSessionId(sessionId)
    try {
      const data = await fetchSessionMessages(sessionId)
      setMessages(data.messages || [])
    } catch (err) {
      setMessages([
        {
          id: `err-${Date.now()}`,
          role: 'assistant',
          content: `加载历史记录失败：${err.message}`,
          isError: true,
        },
      ])
    }
  }

  // 页面启动时：检查后端健康 + 从 SQLite 恢复历史会话列表
  const initApp = async () => {
    setBackendInfo((prev) => ({ ...prev, status: 'checking' }))
    try {
      const health = await checkBackendHealth()
      setBackendInfo({
        status: health.key_configured ? 'ok' : 'no_key',
        model: health.model || 'deepseek-chat',
      })

      const list = await fetchSessions()
      setSessions(list)
      // 刷新页面后自动打开最近聊过的一条会话，真正做到“刷新不丢记录”
      if (list.length > 0) {
        await selectSession(list[0].id)
      }
    } catch {
      setBackendInfo({ status: 'offline', model: '' })
    }
  }

  useEffect(() => {
    initApp()
  }, [])

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages])

  // 点“新建对话”：采用懒创建策略，只切到空白页，发第一句时再由后端建库（避免产生空垃圾记录）
  const handleNewChat = () => {
    if (isStreaming) {
      abortControllerRef.current?.abort()
    }
    setCurrentSessionId(null)
    setMessages([])
    setInput('')
  }

  // 删除某条历史会话
  const handleDeleteSession = async (e, sessionId) => {
    // 阻止点击冒泡，避免点删除垃圾桶时误触发“选中该会话”
    e.stopPropagation()
    try {
      await deleteSession(sessionId)
      const remaining = sessions.filter((item) => item.id !== sessionId)
      setSessions(remaining)

      if (currentSessionId === sessionId) {
        if (remaining.length > 0) {
          await selectSession(remaining[0].id)
        } else {
          setCurrentSessionId(null)
          setMessages([])
        }
      }
    } catch (err) {
      alert(`删除失败：${err.message}`)
    }
  }

  const handleSend = async (overrideText) => {
    const text = (overrideText ?? input).trim()
    if (!text || isStreaming) return

    const userId = `u-${Date.now()}`
    const assistantId = `a-${Date.now() + 1}`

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
        sessionId: currentSessionId,
        message: text,
        signal: controller.signal,
        onSession: (session) => {
          // 后端一建好会话或生成好标题，立刻同步到左侧边栏
          setCurrentSessionId(session.id)
          upsertSessionToTop(session)
        },
        onChunk: (chunk) => {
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
      if (err.name !== 'AbortError') {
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

  const handleKeyDown = (e) => {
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

  const currentSession = sessions.find((s) => s.id === currentSessionId)

  return (
    <div className="flex h-screen bg-[#F8F7F4] text-[#1C1B18]">
      {/* 左侧历史会话栏（样式部分可跳过，只扫一眼 onClick 和 sessions.map） */}
      {sidebarOpen && (
        <aside className="flex w-64 shrink-0 flex-col border-r border-[#E7E4DC] bg-[#F2F0EA]">
          <div className="p-3">
            <button
              onClick={handleNewChat}
              className="flex w-full items-center justify-center gap-2 rounded-xl border border-[#DCD8CE] bg-white px-3 py-2 text-xs font-medium text-[#1C1B18] shadow-2xs transition hover:border-[#BDB8AC] hover:bg-[#FAF9F6]"
            >
              <Plus className="h-3.5 w-3.5" />
              <span>新建对话</span>
            </button>
          </div>

          <div className="flex-1 overflow-y-auto px-2 pb-3">
            <div className="px-2 pb-1.5 text-[11px] font-medium text-[#8C877D]">
              历史会话（{sessions.length}）
            </div>
            {sessions.length === 0 ? (
              <p className="px-2 py-4 text-xs text-[#9B968C]">
                暂无历史记录，发一句消息试试看
              </p>
            ) : (
              <div className="flex flex-col gap-1">
                {sessions.map((session) => {
                  const active = session.id === currentSessionId
                  return (
                    <div
                      key={session.id}
                      onClick={() => selectSession(session.id)}
                      className={`group flex cursor-pointer items-center justify-between rounded-xl px-2.5 py-2 text-xs transition ${
                        active
                          ? 'bg-white font-medium text-[#1C1B18] shadow-2xs'
                          : 'text-[#57534A] hover:bg-[#E8E5DC]'
                      }`}
                    >
                      <div className="flex min-w-0 items-center gap-2">
                        <MessageSquare className="h-3.5 w-3.5 shrink-0 text-[#8C877D]" />
                        <span className="truncate">{session.title}</span>
                      </div>
                      <button
                        onClick={(e) => handleDeleteSession(e, session.id)}
                        title="删除会话"
                        className="ml-1 shrink-0 rounded-md p-1 text-[#9B968C] opacity-0 transition hover:bg-rose-50 hover:text-rose-600 group-hover:opacity-100"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  )
                })}
              </div>
            )}
          </div>
        </aside>
      )}

      {/* 右侧主聊天区域 */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="border-b border-[#E7E4DC] bg-[#F8F7F4]/90 backdrop-blur">
          <div className="mx-auto flex max-w-3xl items-center justify-between px-4 py-3">
            <div className="flex min-w-0 items-center gap-2.5">
              <button
                onClick={() => setSidebarOpen((prev) => !prev)}
                title={sidebarOpen ? '收起侧边栏' : '展开侧边栏'}
                className="rounded-lg p-1.5 text-[#6B675E] transition hover:bg-[#ECEAE3] hover:text-[#1C1B18]"
              >
                <PanelLeft className="h-4 w-4" />
              </button>
              <h1 className="truncate text-sm font-semibold tracking-tight">
                {currentSession ? currentSession.title : 'AI 知识助手'}
              </h1>
              <span className="shrink-0 rounded-full border border-[#E2DFD7] bg-white px-2 py-0.5 text-[11px] text-[#6B675E]">
                阶段 2 · 多轮记忆
              </span>
            </div>

            <button
              onClick={initApp}
              title="点击重新检测后端并刷新会话列表"
              className="flex shrink-0 items-center gap-1.5 rounded-full border border-[#E2DFD7] bg-white px-2.5 py-1 text-xs text-[#57534A] transition hover:border-[#CBC6BA]"
            >
              <span className={`h-2 w-2 rounded-full ${statusBadge.dot}`} />
              <span>{statusBadge.text}</span>
              <RefreshCw className="h-3 w-3 text-[#8C877D]" />
            </button>
          </div>
        </header>

        <main className="flex-1 overflow-y-auto px-4 py-6">
          <div className="mx-auto flex max-w-3xl flex-col gap-5">
            {messages.length === 0 ? (
              <div className="mt-16 flex flex-col items-center text-center">
                <h2 className="text-2xl font-semibold tracking-tight text-[#1C1B18]">
                  已接入 SQLite 数据库与多轮记忆
                </h2>
                <p className="mt-2 max-w-md text-sm leading-relaxed text-[#6B675E]">
                  试着先告诉 AI 你的名字，再追问它“我叫什么”，然后按 F5 刷新页面验证记录是否依然存在。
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
                  title="停止生成（已吐出的字会自动存入数据库）"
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
              对话自动保存至本地 SQLite（backend/chat.db），每次请求携带最近 20 条上下文记忆
            </p>
          </div>
        </footer>
      </div>
    </div>
  )
}
