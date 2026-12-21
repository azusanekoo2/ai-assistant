import { useEffect, useRef, useState } from 'react'
import {
  ArrowUp,
  BookOpen,
  ChevronDown,
  ChevronRight,
  ExternalLink,
  FileText,
  Globe,
  Loader2,
  LogOut,
  MessageSquare,
  PanelLeft,
  PanelLeftClose,
  Search,
  Square,
  SquarePen,
  Trash2,
  Upload,
  X,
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
  uploadDocument,
} from './api/chat'
import AuthPage from './components/AuthPage'
import MarkdownRenderer from './components/MarkdownRenderer'

const SAMPLE_PROMPTS = [
  '联网搜索今天最新的 AI 科技动态，用表格整理 3 条要点',
  '看看我上传的文档里有哪些内容',
  '用 Python 写一段极简快速排序并说明复杂度',
]

const EMPTY_USAGE = {
  prompt_tokens: 0,
  completion_tokens: 0,
  total_tokens: 0,
}

function formatTokenCount(num) {
  return Number(num || 0).toLocaleString('zh-CN')
}

/** 暗色可展开知识库片段与网页参考来源 */
function SourcesCard({ sources }) {
  const [open, setOpen] = useState(false)
  if (!sources || sources.length === 0) return null

  const docCount = sources.filter((s) => s.type !== 'web').length
  const webCount = sources.filter((s) => s.type === 'web').length
  const label =
    docCount > 0 && webCount > 0
      ? `参考了 ${docCount} 处文档片段与 ${webCount} 个网页`
      : webCount > 0
        ? `参考了 ${webCount} 个网页来源`
        : `参考了 ${docCount} 处文档片段`

  return (
    <div className="mb-3 rounded-xl border border-[#303030] bg-[#1B1B1B] text-xs">
      <button
        type="button"
        onClick={() => setOpen((prev) => !prev)}
        className="flex w-full items-center justify-between px-3.5 py-2.5 text-left text-[#D4D4D4] transition-colors hover:text-white"
      >
        <span className="flex items-center gap-2 font-medium">
          {webCount > 0 && docCount === 0 ? (
            <Globe className="h-3.5 w-3.5 text-[#9B9B9B]" />
          ) : (
            <BookOpen className="h-3.5 w-3.5 text-[#9B9B9B]" />
          )}
          <span>{label}</span>
        </span>
        {open ? (
          <ChevronDown className="h-3.5 w-3.5 text-[#9B9B9B]" />
        ) : (
          <ChevronRight className="h-3.5 w-3.5 text-[#9B9B9B]" />
        )}
      </button>

      {open && (
        <div className="space-y-2 border-t border-[#2E2E2E] p-3">
          {sources.map((src, idx) => {
            if (src.type === 'web') {
              const safeUrl =
                src.url && /^https?:\/\//i.test(src.url) ? src.url : ''
              return (
                <div
                  key={`web-${src.url || idx}-${idx}`}
                  className="rounded-lg bg-[#242424] p-3"
                >
                  <div className="mb-1 flex items-center justify-between gap-2">
                    {safeUrl ? (
                      <a
                        href={safeUrl}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="flex min-w-0 items-center gap-1.5 font-medium text-[#7AB7FF] hover:underline"
                      >
                        <Globe className="h-3.5 w-3.5 shrink-0" />
                        <span className="truncate">{src.title || safeUrl}</span>
                        <ExternalLink className="h-3 w-3 shrink-0" />
                      </a>
                    ) : (
                      <span className="truncate font-medium text-[#ECECEC]">
                        {src.title}
                      </span>
                    )}
                    <span className="shrink-0 text-[#9B9B9B]">网页</span>
                  </div>
                  {src.content && (
                    <p className="line-clamp-3 leading-relaxed text-[#B4B4B4]">
                      {src.content}
                    </p>
                  )}
                </div>
              )
            }

            return (
              <div
                key={`doc-${src.doc_id}-${src.chunk_index}-${idx}`}
                className="rounded-lg bg-[#242424] p-3"
              >
                <div className="mb-1 flex flex-wrap items-center justify-between gap-2 text-[#9B9B9B]">
                  <span className="font-medium text-[#ECECEC]">
                    {src.filename}（片段 {src.chunk_index}）
                  </span>
                  <span>
                    相关度 {Math.round((src.vector_score || 0) * 100)}%
                  </span>
                </div>
                <p className="line-clamp-4 whitespace-pre-wrap leading-relaxed text-[#B4B4B4]">
                  {src.content}
                </p>
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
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

  // 会话搜索防抖：同时检索标题与消息正文
  useEffect(() => {
    if (!user) return
    let cancelled = false
    const timer = setTimeout(async () => {
      setIsSearchingSessions(true)
      try {
        const list = await fetchSessions(sessionQuery)
        if (!cancelled) {
          setSessions(list)
        }
      } catch {
        // 401 已由全局拦截处理
      } finally {
        if (!cancelled) {
          setIsSearchingSessions(false)
        }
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
    if (isStreaming) {
      abortControllerRef.current?.abort()
    }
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
        signal: controller.signal,
        onSession: (session) => {
          setCurrentSessionId(session.id)
          upsertSessionToTop(session)
        },
        onToolEvent: (evt) => {
          setMessages((prev) =>
            prev.map((msg) =>
              msg.id === assistantId
                ? {
                    ...msg,
                    toolStatus: evt.status === 'calling' ? evt : null,
                  }
                : msg,
            ),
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

  const handleStop = () => {
    abortControllerRef.current?.abort()
  }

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
      {/* 移动端侧栏遮罩 */}
      {sidebarOpen && (
        <div
          onClick={() => setSidebarOpen(false)}
          className="fixed inset-0 z-20 bg-black/60 md:hidden"
        />
      )}

      {/* 左侧边栏（仿 ChatGPT 暗色 #171717）：收起按钮位于侧边栏内部顶部右侧 */}
      {sidebarOpen && (
        <aside className="fixed inset-y-0 left-0 z-30 flex w-[260px] shrink-0 flex-col bg-[#171717] md:static">
          {/* 侧边栏顶行：收起按钮在侧边栏内部，紧邻新对话图标 */}
          <div className="flex h-13 items-center justify-between px-3">
            <button
              type="button"
              onClick={() => setSidebarOpen(false)}
              title="收起侧边栏"
              className="rounded-lg p-2 text-[#B4B4B4] transition-colors hover:bg-[#2F2F2F] hover:text-white"
            >
              <PanelLeftClose className="h-4.5 w-4.5" />
            </button>
            <button
              type="button"
              onClick={handleNewChat}
              title="新对话"
              className="rounded-lg p-2 text-[#B4B4B4] transition-colors hover:bg-[#2F2F2F] hover:text-white"
            >
              <SquarePen className="h-4.5 w-4.5" />
            </button>
          </div>

          {/* 搜索会话框 */}
          <div className="px-2.5 pb-2">
            <div className="flex items-center gap-2 rounded-lg border border-[#2B2B2B] bg-[#212121] px-2.5 py-1.5 transition-colors focus-within:border-[#4A4A4A]">
              <Search className="h-3.5 w-3.5 shrink-0 text-[#8E8E8E]" />
              <input
                type="text"
                value={sessionQuery}
                onChange={(e) => setSessionQuery(e.target.value)}
                placeholder="搜索对话"
                className="w-full min-w-0 bg-transparent text-xs text-[#ECECEC] placeholder-[#7A7A7A] focus:outline-none"
              />
              {sessionQuery && (
                <button
                  type="button"
                  onClick={() => setSessionQuery('')}
                  title="清空搜索"
                  className="shrink-0 rounded p-0.5 text-[#8E8E8E] transition-colors hover:text-white"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              )}
            </div>
          </div>

          {/* 历史会话列表 */}
          <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-3">
            <div className="flex items-center justify-between px-2.5 pt-1 pb-2 text-xs font-medium text-[#8E8E8E]">
              <span>{sessionQuery.trim() ? '搜索结果' : '对话记录'}</span>
              {isSearchingSessions && (
                <Loader2 className="h-3 w-3 animate-spin text-[#8E8E8E]" />
              )}
            </div>
            {sessions.length === 0 ? (
              <p className="px-2.5 py-2 text-xs text-[#7A7A7A]">
                {sessionQuery.trim() ? '未找到相关对话' : '暂无对话记录'}
              </p>
            ) : (
              <div className="space-y-0.5">
                {sessions.map((session) => {
                  const active = session.id === currentSessionId
                  return (
                    <div
                      key={session.id}
                      onClick={() => selectSession(session.id)}
                      className={`group flex cursor-pointer items-center justify-between rounded-lg px-2.5 py-2 text-sm transition-colors ${
                        active
                          ? 'bg-[#2F2F2F] text-white'
                          : 'text-[#DCDCDC] hover:bg-[#242424]'
                      }`}
                    >
                      <div className="flex min-w-0 items-center gap-2">
                        <MessageSquare className="h-3.5 w-3.5 shrink-0 text-[#8E8E8E]" />
                        <span className="truncate">{session.title}</span>
                      </div>
                      <button
                        type="button"
                        onClick={(e) => handleDeleteSession(e, session.id)}
                        title="删除对话"
                        className="ml-1 shrink-0 rounded-md p-1 text-[#8E8E8E] opacity-0 transition-opacity hover:text-rose-400 group-hover:opacity-100"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  )
                })}
              </div>
            )}
          </div>

          {/* 文档资料区 */}
          <div className="flex max-h-[34%] flex-col border-t border-[#262626] px-3 py-3">
            <div className="mb-2 flex items-center justify-between">
              <span className="text-xs font-medium text-[#8E8E8E]">
                文档资料（{documents.length}）
              </span>

              <input
                ref={fileInputRef}
                type="file"
                accept=".txt,.md,.pdf"
                onChange={handleFileChange}
                className="hidden"
              />
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                disabled={isUploading}
                className="flex items-center gap-1 rounded-md px-2 py-1 text-xs text-[#DCDCDC] transition-colors hover:bg-[#2F2F2F] hover:text-white disabled:opacity-50"
              >
                {isUploading ? (
                  <>
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    <span>处理中</span>
                  </>
                ) : (
                  <>
                    <Upload className="h-3.5 w-3.5" />
                    <span>上传</span>
                  </>
                )}
              </button>
            </div>

            {backendInfo.status === 'ok' && !backendInfo.embeddingConfigured && (
              <p className="mb-2 rounded-lg bg-amber-500/10 px-2.5 py-2 text-xs text-amber-300">
                未配置向量模型密钥，暂无法上传文档。
              </p>
            )}

            {uploadError && (
              <p className="mb-2 rounded-lg bg-rose-500/10 px-2.5 py-2 text-xs text-rose-300">
                {uploadError}
              </p>
            )}

            <div className="flex-1 overflow-y-auto">
              {documents.length === 0 ? (
                <p className="py-1 text-xs leading-relaxed text-[#7A7A7A]">
                  支持 .md / .txt / .pdf，上传后提问会自动检索。
                </p>
              ) : (
                <div className="space-y-0.5">
                  {documents.map((doc) => (
                    <div
                      key={doc.id}
                      className="group flex items-center justify-between rounded-lg px-2 py-1.5 text-xs text-[#D4D4D4] hover:bg-[#242424]"
                    >
                      <div className="flex min-w-0 items-center gap-1.5">
                        <FileText className="h-3.5 w-3.5 shrink-0 text-[#8E8E8E]" />
                        <span className="truncate">{doc.filename}</span>
                      </div>
                      <button
                        type="button"
                        onClick={() => handleDeleteDoc(doc.id)}
                        title="删除文档"
                        className="ml-1 shrink-0 rounded p-0.5 text-[#8E8E8E] opacity-0 transition-opacity hover:text-rose-400 group-hover:opacity-100"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>

          {/* 底部账号与用量栏 */}
          <div className="border-t border-[#262626] px-3 py-3">
            <div className="mb-2.5 flex items-center justify-between text-xs text-[#8E8E8E]">
              <span>累计用量</span>
              <span
                title={`输入 ${formatTokenCount(usage.prompt_tokens)} / 输出 ${formatTokenCount(usage.completion_tokens)}`}
                className="font-medium text-[#DCDCDC] tabular-nums"
              >
                {formatTokenCount(usage.total_tokens)} tokens
              </span>
            </div>

            <div className="flex items-center justify-between gap-2">
              <div className="flex min-w-0 items-center gap-2">
                <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-[#2F2F2F] text-xs font-medium text-[#ECECEC] uppercase">
                  {user.username.slice(0, 1)}
                </div>
                <span className="truncate text-sm font-medium text-[#ECECEC]">
                  {user.username}
                </span>
              </div>

              <button
                type="button"
                onClick={() => handleLogout('')}
                title="退出登录"
                className="flex shrink-0 items-center gap-1 rounded-md px-2 py-1 text-xs text-[#9B9B9B] transition-colors hover:bg-[#2F2F2F] hover:text-white"
              >
                <LogOut className="h-3.5 w-3.5" />
                <span>退出</span>
              </button>
            </div>
          </div>
        </aside>
      )}

      {/* 右侧主区（ChatGPT 暗色 #212121） */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-13 items-center justify-between px-4">
          <div className="flex min-w-0 items-center gap-1.5">
            {/* 仅在侧边栏收起时，主区左上角才出现展开按钮与快捷新对话 */}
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
              messages.map((msg) => {
                const msgTokens =
                  (msg.prompt_tokens || 0) + (msg.completion_tokens || 0)

                if (msg.role === 'user') {
                  return (
                    <div key={msg.id} className="flex justify-end">
                      <div className="max-w-[78%] rounded-3xl bg-[#2F2F2F] px-4.5 py-3 text-[15px] leading-[1.7] whitespace-pre-wrap break-words text-[#ECECEC]">
                        {msg.content}
                      </div>
                    </div>
                  )
                }

                return (
                  <div key={msg.id} className="min-w-0">
                    {msg.toolStatus && (
                      <div className="mb-2.5 flex items-center gap-2 text-xs text-[#9B9B9B]">
                        {msg.toolStatus.name === 'web_search' ||
                        msg.toolStatus.name === 'fetch_webpage' ? (
                          <Globe className="h-3.5 w-3.5" />
                        ) : (
                          <Search className="h-3.5 w-3.5" />
                        )}
                        <span className="truncate">
                          {msg.toolStatus.name === 'list_documents'
                            ? '正在查看已上传的文档'
                            : msg.toolStatus.name === 'web_search'
                              ? `正在搜索网页：${msg.toolStatus.detail || '相关资料'}`
                              : msg.toolStatus.name === 'fetch_webpage'
                                ? `正在读取网页：${msg.toolStatus.detail || ''}`
                                : `正在检索文档：${msg.toolStatus.detail || '相关内容'}`}
                        </span>
                      </div>
                    )}

                    <SourcesCard sources={msg.sources} />

                    {msg.isError ? (
                      <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-sm text-rose-300">
                        {msg.content}
                      </div>
                    ) : (
                      <div className="min-w-0">
                        <MarkdownRenderer content={msg.content} />
                        {msg.streaming && !msg.toolStatus && (
                          <span className="typing-cursor" />
                        )}
                      </div>
                    )}

                    {!msg.streaming && msgTokens > 0 && (
                      <div className="mt-2 text-xs text-[#7A7A7A] tabular-nums">
                        消耗 {formatTokenCount(msgTokens)} tokens（输入{' '}
                        {formatTokenCount(msg.prompt_tokens)}，输出{' '}
                        {formatTokenCount(msg.completion_tokens)}）
                      </div>
                    )}
                  </div>
                )
              })
            )}
            <div ref={bottomRef} />
          </div>
        </main>

        {/* ChatGPT 风格底部悬浮圆角输入台（#2F2F2F） */}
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
