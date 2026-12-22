import { useEffect, useRef, useState } from 'react'
import {
  ArrowUp,
  Loader2,
  PanelLeft,
  Square,
  SquarePen,
} from 'lucide-react'
import {
  checkBackendHealth,
  clearStoredToken,
  deleteDocument,
  deleteSession,
  fetchCurrentUser,
  fetchDocuments,
  fetchSessionMessages,
  fetchSessions,
  getStoredToken,
  setStoredToken,
  setUnauthorizedHandler,
  streamChat,
  submitApprovalDecision,
  uploadDocument,
} from './api/chat'
import AuthPage from './components/AuthPage'
import MessageItem from './components/MessageItem'
import Sidebar from './components/Sidebar'

const SAMPLE_PROMPTS = [
  '用 MCP 计算器算一下 (1280 * 0.85 + 39.9) / 3 保留两位小数',
  '联网搜索今天最新的 AI 科技动态，用表格整理 3 条要点',
  '看看我上传的文档里有哪些内容',
]

const EMPTY_USAGE = {
  prompt_tokens: 0,
  completion_tokens: 0,
  total_tokens: 0,
}

export default function App() {
  const [authChecking, setAuthChecking] = useState(true)
  const [authNotice, setAuthNotice] = useState('')
  const [user, setUser] = useState(null)
  const [usage, setUsage] = useState(EMPTY_USAGE)

  const [sessions, setSessions] = useState([])
  const [sessionQuery, setSessionQuery] = useState('')
  const [isSearchingSessions, setIsSearchingSessions] = useState(false)
  const [currentSessionId, setCurrentSessionId] = useState(null)
  const [documents, setDocuments] = useState([])
  const [isUploading, setIsUploading] = useState(false)
  const [uploadError, setUploadError] = useState('')
  const [sidebarOpen, setSidebarOpen] = useState(() =>
    typeof window !== 'undefined' ? window.innerWidth >= 768 : true,
  )

  const [messages, setMessages] = useState([])
  const [input, setInput] = useState('')
  const [chatMode, setChatMode] = useState('fast')
  const [isStreaming, setIsStreaming] = useState(false)
  const [backendInfo, setBackendInfo] = useState({
    status: 'checking',
    model: '',
    embeddingConfigured: false,
    embeddingModel: '',
  })

  const bottomRef = useRef(null)
  const abortControllerRef = useRef(null)
  const fileInputRef = useRef(null)

  const resetWorkspaceState = () => {
    abortControllerRef.current?.abort()
    setSessions([])
    setSessionQuery('')
    setCurrentSessionId(null)
    setDocuments([])
    setMessages([])
    setInput('')
    setUploadError('')
    setUsage(EMPTY_USAGE)
    setIsStreaming(false)
  }

  const handleLogout = (notice = '') => {
    clearStoredToken()
    resetWorkspaceState()
    setUser(null)
    setAuthNotice(notice)
  }

  useEffect(() => {
    setUnauthorizedHandler((detail) => {
      resetWorkspaceState()
      setUser(null)
      setAuthNotice(detail || '登录状态已过期，请重新登录')
    })
    return () => setUnauthorizedHandler(null)
  }, [])

  useEffect(() => {
    const handleResize = () => {
      if (window.innerWidth < 768) {
        setSidebarOpen(false)
      }
    }
    window.addEventListener('resize', handleResize)
    return () => window.removeEventListener('resize', handleResize)
  }, [])

  const upsertSessionToTop = (session) => {
    setSessions((prev) => [
      session,
      ...prev.filter((item) => item.id !== session.id),
    ])
  }

  const selectSession = async (sessionId) => {
    if (isStreaming) {
      abortControllerRef.current?.abort()
    }
    setCurrentSessionId(sessionId)
    try {
      const data = await fetchSessionMessages(sessionId)
      setMessages(data.messages || [])
      if (typeof window !== 'undefined' && window.innerWidth < 768) {
        setSidebarOpen(false)
      }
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

  const loadHealth = async () => {
    setBackendInfo((prev) => ({ ...prev, status: 'checking' }))
    try {
      const health = await checkBackendHealth()
      setBackendInfo({
        status: health.key_configured ? 'ok' : 'no_key',
        model: health.model || 'deepseek-chat',
        embeddingConfigured: Boolean(health.embedding_configured),
        embeddingModel: health.embedding_model || '',
      })
      return true
    } catch {
      setBackendInfo((prev) => ({ ...prev, status: 'offline' }))
      return false
    }
  }

  const loadWorkspaceData = async () => {
    const [meData, sessionList, docList] = await Promise.all([
      fetchCurrentUser(),
      fetchSessions(),
      fetchDocuments(),
    ])
    setUser(meData.user)
    setUsage(meData.usage || EMPTY_USAGE)
    setSessions(sessionList)
    setDocuments(docList)

    if (sessionList.length > 0) {
      await selectSession(sessionList[0].id)
    } else {
      setCurrentSessionId(null)
      setMessages([])
    }
  }

  const bootstrapApp = async () => {
    setAuthChecking(true)
    const healthy = await loadHealth()
    const savedToken = getStoredToken()
    if (!healthy || !savedToken) {
      setAuthChecking(false)
      return
    }
    try {
      await loadWorkspaceData()
    } catch {
      // 401 已由全局回调清理
    } finally {
      setAuthChecking(false)
    }
  }

  useEffect(() => {
    bootstrapApp()
  }, [])

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages])

  // 会话搜索防抖：同时匹配标题与历史消息正文
  useEffect(() => {
    if (!user) return
    let cancelled = false
    const timer = setTimeout(async () => {
      setIsSearchingSessions(true)
      try {
        const list = await fetchSessions(sessionQuery)
        if (!cancelled) setSessions(list)
      } catch {
        // 401 已由全局拦截处理
      } finally {
        if (!cancelled) setIsSearchingSessions(false)
      }
    }, 200)

    return () => {
      cancelled = true
      clearTimeout(timer)
    }
  }, [sessionQuery, user])

  const handleAuthSuccess = async (authData) => {
    setStoredToken(authData.token)
    setAuthNotice('')
    setUser(authData.user)
    setUsage(authData.usage || EMPTY_USAGE)
    await loadHealth()
    try {
      const [sessionList, docList] = await Promise.all([
        fetchSessions(),
        fetchDocuments(),
      ])
      setSessions(sessionList)
      setDocuments(docList)
      if (sessionList.length > 0) {
        await selectSession(sessionList[0].id)
      } else {
        setCurrentSessionId(null)
        setMessages([])
      }
    } catch {
      // ignore
    }
  }

  const handleRefresh = async () => {
    const ok = await loadHealth()
    if (ok && user) {
      try {
        await loadWorkspaceData()
      } catch {
        // ignore
      }
    }
  }

  const handleNewChat = () => {
    if (isStreaming) abortControllerRef.current?.abort()
    setCurrentSessionId(null)
    setMessages([])
    setInput('')
    if (typeof window !== 'undefined' && window.innerWidth < 768) {
      setSidebarOpen(false)
    }
  }

  const handleDeleteSession = async (e, sessionId) => {
    e.stopPropagation()
    try {
      await deleteSession(sessionId)
      const remaining = sessions.filter((item) => item.id !== sessionId)
      setSessions(remaining)

      fetchCurrentUser()
        .then((me) => setUsage(me.usage || EMPTY_USAGE))
        .catch(() => {})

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

  const handleFileChange = async (e) => {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (!file) return

    setUploadError('')
    setIsUploading(true)
    try {
      const newDoc = await uploadDocument(file)
      setDocuments((prev) => [newDoc, ...prev])
    } catch (err) {
      setUploadError(err.message)
    } finally {
      setIsUploading(false)
    }
  }

  const handleDeleteDoc = async (docId) => {
    try {
      await deleteDocument(docId)
      setDocuments((prev) => prev.filter((d) => d.id !== docId))
    } catch (err) {
      setUploadError(err.message)
    }
  }

  const handleResolveApproval = async (approvalId, approved) => {
    try {
      await submitApprovalDecision(approvalId, approved)
      setMessages((prev) =>
        prev.map((m) =>
          m.pendingApproval?.approval_id === approvalId
            ? {
                ...m,
                pendingApproval: {
                  ...m.pendingApproval,
                  status: 'resolved',
                  approved,
                },
              }
            : m,
        ),
      )
    } catch {
      // 忽略已超时或重复点击错误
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
      {
        id: assistantId,
        role: 'assistant',
        content: '',
        sources: [],
        trace: null,
        pendingApproval: null,
        toolStatus: null,
        prompt_tokens: 0,
        completion_tokens: 0,
        streaming: true,
      },
    ])
    setInput('')
    setIsStreaming(true)

    const controller = new AbortController()
    abortControllerRef.current = controller

    try {
      await streamChat({
        sessionId: currentSessionId,
        message: text,
        mode: chatMode,
        signal: controller.signal,
        onSession: (session) => {
          setCurrentSessionId(session.id)
          upsertSessionToTop(session)
        },
        onToolEvent: (evt) => {
          setMessages((prev) =>
            prev.map((msg) =>
              msg.id === assistantId
                ? { ...msg, toolStatus: evt.status === 'calling' ? evt : null }
                : msg,
            ),
          )
        },
        onApprovalRequest: (req) => {
          setMessages((prev) =>
            prev.map((msg) =>
              msg.id === assistantId
                ? { ...msg, pendingApproval: { ...req, status: 'pending' } }
                : msg,
            ),
          )
        },
        onApprovalResult: (res) => {
          setMessages((prev) =>
            prev.map((msg) =>
              msg.id === assistantId && msg.pendingApproval?.approval_id === res.approval_id
                ? {
                    ...msg,
                    pendingApproval: {
                      ...msg.pendingApproval,
                      status: 'resolved',
                      approved: res.approved,
                    },
                  }
                : msg,
            ),
          )
        },
        onTrace: (trace) => {
          setMessages((prev) =>
            prev.map((msg) => (msg.id === assistantId ? { ...msg, trace } : msg)),
          )
        },
        onSources: (sources) => {
          setMessages((prev) =>
            prev.map((msg) =>
              msg.id === assistantId ? { ...msg, sources } : msg,
            ),
          )
        },
        onUsage: (totalUsage, turnUsage) => {
          setUsage(totalUsage)
          if (turnUsage) {
            setMessages((prev) =>
              prev.map((msg) =>
                msg.id === assistantId
                  ? {
                      ...msg,
                      prompt_tokens: turnUsage.prompt_tokens || 0,
                      completion_tokens: turnUsage.completion_tokens || 0,
                    }
                  : msg,
              ),
            )
          }
        },
        onChunk: (chunk) => {
          setMessages((prev) =>
            prev.map((msg) =>
              msg.id === assistantId
                ? { ...msg, content: msg.content + chunk, toolStatus: null }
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
                  content: msg.content || `请求失败：${err.message}`,
                  isError: true,
                }
              : msg,
          ),
        )
      }
    } finally {
      setMessages((prev) =>
        prev.map((msg) =>
          msg.id === assistantId
            ? { ...msg, streaming: false, toolStatus: null }
            : msg,
        ),
      )
      setIsStreaming(false)
      abortControllerRef.current = null
    }
  }

  const handleStop = () => abortControllerRef.current?.abort()

  const handleKeyDown = (e) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault()
      handleSend()
    }
  }

  if (authChecking) {
    return (
      <div className="flex h-screen items-center justify-center bg-[#212121] text-sm text-[#9B9B9B]">
        <Loader2 className="mr-2 h-4 w-4 animate-spin text-[#ECECEC]" />
        <span>正在加载</span>
      </div>
    )
  }

  if (!user) {
    return (
      <AuthPage
        backendStatus={backendInfo.status}
        initialNotice={authNotice}
        onAuthSuccess={handleAuthSuccess}
      />
    )
  }

  const currentSession = sessions.find((s) => s.id === currentSessionId)

  return (
    <div className="flex h-screen bg-[#212121] text-[#ECECEC]">
      {sidebarOpen && (
        <div
          onClick={() => setSidebarOpen(false)}
          className="fixed inset-0 z-20 bg-black/60 md:hidden"
        />
      )}

      {sidebarOpen && (
        <Sidebar
          user={user}
          usage={usage}
          sessions={sessions}
          currentSessionId={currentSessionId}
          sessionQuery={sessionQuery}
          isSearchingSessions={isSearchingSessions}
          documents={documents}
          isUploading={isUploading}
          uploadError={uploadError}
          backendInfo={backendInfo}
          fileInputRef={fileInputRef}
          onClose={() => setSidebarOpen(false)}
          onNewChat={handleNewChat}
          onSearchChange={setSessionQuery}
          onSelectSession={selectSession}
          onDeleteSession={handleDeleteSession}
          onFileChange={handleFileChange}
          onDeleteDoc={handleDeleteDoc}
          onLogout={handleLogout}
        />
      )}

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-13 items-center justify-between px-4">
          <div className="flex min-w-0 items-center gap-1.5">
            {!sidebarOpen && (
              <>
                <button
                  type="button"
                  onClick={() => setSidebarOpen(true)}
                  title="展开侧边栏"
                  className="rounded-lg p-2 text-[#B4B4B4] transition-colors hover:bg-[#2F2F2F] hover:text-white"
                >
                  <PanelLeft className="h-4.5 w-4.5" />
                </button>
                <button
                  type="button"
                  onClick={handleNewChat}
                  title="新对话"
                  className="rounded-lg p-2 text-[#B4B4B4] transition-colors hover:bg-[#2F2F2F] hover:text-white"
                >
                  <SquarePen className="h-4.5 w-4.5" />
                </button>
              </>
            )}
            <h1 className="truncate px-1 text-sm font-medium text-[#D4D4D4]">
              {currentSession ? currentSession.title : '知识助手'}
            </h1>
          </div>

          {backendInfo.status === 'offline' && (
            <button
              type="button"
              onClick={handleRefresh}
              className="rounded-lg bg-rose-500/15 px-2.5 py-1 text-xs font-medium text-rose-300 hover:bg-rose-500/25"
            >
              服务未连接，点击重试
            </button>
          )}
          {backendInfo.status === 'no_key' && (
            <button
              type="button"
              onClick={handleRefresh}
              className="rounded-lg bg-amber-500/15 px-2.5 py-1 text-xs font-medium text-amber-300 hover:bg-amber-500/25"
            >
              未配置模型密钥
            </button>
          )}
        </header>

        <main className="flex-1 overflow-y-auto px-4 py-6">
          <div className="mx-auto flex max-w-3xl flex-col gap-7">
            {messages.length === 0 ? (
              <div className="mt-16 flex flex-col items-center text-center">
                <h2 className="text-[22px] font-semibold tracking-tight text-white">
                  有什么可以帮你的，{user.username}？
                </h2>

                <div className="mt-7 grid w-full max-w-2xl gap-2.5 sm:grid-cols-3">
                  {SAMPLE_PROMPTS.map((prompt) => (
                    <button
                      key={prompt}
                      type="button"
                      onClick={() => handleSend(prompt)}
                      className="rounded-2xl border border-[#343434] bg-[#2A2A2A]/60 p-3.5 text-left text-xs leading-relaxed text-[#D4D4D4] transition-colors hover:border-[#4A4A4A] hover:bg-[#2F2F2F]"
                    >
                      {prompt}
                    </button>
                  ))}
                </div>
              </div>
            ) : (
              messages.map((msg) => (
                <MessageItem
                  key={msg.id}
                  msg={msg}
                  onResolveApproval={handleResolveApproval}
                />
              ))
            )}
            <div ref={bottomRef} />
          </div>
        </main>

        <footer className="px-4 pt-2 pb-5">
          <div className="mx-auto max-w-3xl">
            <div className="flex items-end gap-2 rounded-3xl border border-[#3A3A3A] bg-[#2F2F2F] p-2.5 transition-colors focus-within:border-[#525252]">
              <textarea
                rows={1}
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={handleKeyDown}
                placeholder="给知识助手发消息"
                className="max-h-36 flex-1 resize-none bg-transparent px-3 py-1.5 text-sm text-[#ECECEC] placeholder-[#9B9B9B] focus:outline-none"
              />
              <button
                type="button"
                disabled={isStreaming}
                onClick={() => setChatMode((m) => (m === 'fast' ? 'deep' : 'fast'))}
                title="切换快速（deepseek-flash）或深度思考（deepseek-v4-pro）模式"
                className={`h-8 shrink-0 rounded-full border px-2.5 text-xs font-medium transition-colors disabled:opacity-50 ${
                  chatMode === 'deep'
                    ? 'border-[#5A5A5A] bg-[#3A3A3A] text-white'
                    : 'border-[#3A3A3A] bg-transparent text-[#9B9B9B] hover:bg-[#383838] hover:text-[#ECECEC]'
                }`}
              >
                {chatMode === 'deep' ? '深度 Pro' : '快速 Flash'}
              </button>
              {isStreaming ? (
                <button
                  type="button"
                  onClick={handleStop}
                  title="停止生成"
                  className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-white text-[#171717] transition-colors hover:bg-[#D4D4D4]"
                >
                  <Square className="h-3 w-3 fill-current" />
                </button>
              ) : (
                <button
                  type="button"
                  onClick={() => handleSend()}
                  disabled={!input.trim()}
                  title="发送"
                  className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-white text-[#171717] transition-colors hover:bg-[#D4D4D4] disabled:cursor-not-allowed disabled:bg-[#424242] disabled:text-[#212121]"
                >
                  <ArrowUp className="h-4 w-4" />
                </button>
              )}
            </div>
          </div>
        </footer>
      </div>
    </div>
  )
}
