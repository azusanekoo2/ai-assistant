import { useEffect, useRef, useState } from 'react'
import {
  ArrowUp,
  BookOpen,
  ChevronDown,
  ChevronRight,
  Coins,
  ExternalLink,
  FileText,
  Globe,
  Loader2,
  LogOut,
  MessageSquare,
  PanelLeft,
  Plus,
  RefreshCw,
  Search,
  Square,
  Trash2,
  Upload,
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
  '帮我联网搜索今天最新的 AI 科技新闻，并用表格整理 3 条要点',
  '看看我知识库里目前上传了哪些资料？',
  '用 Python 写一段极简快速排序，并用 Markdown 解释时间复杂度',
]

const EMPTY_USAGE = {
  prompt_tokens: 0,
  completion_tokens: 0,
  total_tokens: 0,
}

function formatTokenCount(num) {
  return Number(num || 0).toLocaleString('zh-CN')
}

/** 可展开核对原文的知识库片段 + 联网网页统一引用来源卡片 */
function SourcesCard({ sources }) {
  const [open, setOpen] = useState(false)
  if (!sources || sources.length === 0) return null

  const docCount = sources.filter((s) => s.type !== 'web').length
  const webCount = sources.filter((s) => s.type === 'web').length
  const summaryParts = []
  if (docCount > 0) summaryParts.push(`${docCount} 个知识库片段`)
  if (webCount > 0) summaryParts.push(`${webCount} 个网页来源`)

  return (
    <div className="mb-2.5 rounded-xl border border-[#E7E4DC] bg-[#FAF9F6] text-xs">
      <button
        onClick={() => setOpen((prev) => !prev)}
        className="flex w-full items-center justify-between px-3 py-2 text-left text-[#57534A] transition hover:text-[#1C1B18]"
      >
        <span className="flex items-center gap-1.5 font-medium">
          {webCount > 0 && docCount === 0 ? (
            <Globe className="h-3.5 w-3.5 text-[#7A756B]" />
          ) : (
            <BookOpen className="h-3.5 w-3.5 text-[#7A756B]" />
          )}
          <span>参考了 {summaryParts.join(' · ')}（点击核对来源）</span>
        </span>
        {open ? (
          <ChevronDown className="h-3.5 w-3.5 text-[#8C877D]" />
        ) : (
          <ChevronRight className="h-3.5 w-3.5 text-[#8C877D]" />
        )}
      </button>

      {open && (
        <div className="flex flex-col gap-2 border-t border-[#ECEAE3] p-3">
          {sources.map((src, idx) => {
            if (src.type === 'web') {
              const safeUrl =
                src.url && /^https?:\/\//i.test(src.url) ? src.url : ''
              return (
                <div
                  key={`web-${src.url || idx}-${idx}`}
                  className="rounded-lg border border-[#E7E4DC] bg-white p-2.5"
                >
                  <div className="mb-1 flex items-center justify-between gap-2 text-[11px]">
                    {safeUrl ? (
                      <a
                        href={safeUrl}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="flex min-w-0 items-center gap-1.5 font-medium text-[#2563EB] hover:underline"
                      >
                        <Globe className="h-3 w-3 shrink-0" />
                        <span className="truncate">{src.title || safeUrl}</span>
                        <ExternalLink className="h-3 w-3 shrink-0" />
                      </a>
                    ) : (
                      <span className="truncate font-medium text-[#1C1B18]">
                        {src.title}
                      </span>
                    )}
                    <span className="shrink-0 rounded bg-[#F5F3EE] px-1.5 py-0.5 text-[10px] text-[#7A756B]">
                      网页
                    </span>
                  </div>
                  {src.content && (
                    <p className="line-clamp-3 whitespace-pre-wrap leading-relaxed text-[#44413A]">
                      {src.content}
                    </p>
                  )}
                </div>
              )
            }

            return (
              <div
                key={`doc-${src.doc_id}-${src.chunk_index}-${idx}`}
                className="rounded-lg border border-[#E7E4DC] bg-white p-2.5"
              >
                <div className="mb-1 flex flex-wrap items-center justify-between gap-2 text-[11px] text-[#7A756B]">
                  <span className="font-medium text-[#1C1B18]">
                    {src.filename} · #片段{src.chunk_index}
                  </span>
                  <span>
                    语义 {Math.round((src.vector_score || 0) * 100)}% · 关键词{' '}
                    {Math.round((src.keyword_score || 0) * 100)}%
                  </span>
                </div>
                <p className="line-clamp-4 whitespace-pre-wrap leading-relaxed text-[#44413A]">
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
  // ===== 阶段 4：登录态与 Token 统计 =====
  const [authChecking, setAuthChecking] = useState(true)
  const [authNotice, setAuthNotice] = useState('')
  const [user, setUser] = useState(null)
  const [usage, setUsage] = useState(EMPTY_USAGE)

  // ===== 会话与知识库状态 =====
  const [sessions, setSessions] = useState([])
  const [currentSessionId, setCurrentSessionId] = useState(null)
  const [documents, setDocuments] = useState([])
  const [isUploading, setIsUploading] = useState(false)
  const [uploadError, setUploadError] = useState('')
  const [sidebarOpen, setSidebarOpen] = useState(() =>
    typeof window !== 'undefined' ? window.innerWidth >= 768 : true,
  )

  // ===== 对话主线状态 =====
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

  // 注册全局 401 处理：Token 失效时平滑退出并提示重新登录
  useEffect(() => {
    setUnauthorizedHandler((detail) => {
      resetWorkspaceState()
      setUser(null)
      setAuthNotice(detail || '登录状态已过期，请重新登录')
    })
    return () => setUnauthorizedHandler(null)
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

  /** 加载当前登录用户的会话、文档与最新 Token 用量 */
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

  // 页面启动：检查后端健康 + 若本地有 JWT 则自动恢复登录态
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
      // 401 已由全局回调清理；其他网络错误保持在登录页即可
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
      // 交由统一错误态处理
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

      // 删除会话后同步刷新一次累计 Token 统计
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

  // 启动校验登录态时的极简过渡
  if (authChecking) {
    return (
      <div className="flex h-screen items-center justify-center bg-[#F8F7F4] text-sm text-[#7A756B]">
        <Loader2 className="mr-2 h-4 w-4 animate-spin" />
        <span>正在恢复工作台...</span>
      </div>
    )
  }

  // 未登录时渲染登录 / 注册页
  if (!user) {
    return (
      <AuthPage
        backendStatus={backendInfo.status}
        initialNotice={authNotice}
        onAuthSuccess={handleAuthSuccess}
      />
    )
  }

  const statusBadge = {
    checking: { dot: 'bg-amber-400', text: '检测后端中...' },
    ok: { dot: 'bg-emerald-500', text: `已连接 · ${backendInfo.model}` },
    no_key: { dot: 'bg-amber-500', text: '未配置 DeepSeek Key' },
    offline: { dot: 'bg-rose-500', text: '后端未启动' },
  }[backendInfo.status]

  const currentSession = sessions.find((s) => s.id === currentSessionId)

  return (
    <div className="flex h-screen bg-[#F8F7F4] text-[#1C1B18]">
      {/* 左侧边栏：历史会话 + 个人知识库 + 账号与 Token 用量 */}
      {sidebarOpen && (
        <aside className="flex w-68 shrink-0 flex-col border-r border-[#E7E4DC] bg-[#F2F0EA]">
          <div className="p-3">
            <button
              onClick={handleNewChat}
              className="flex w-full items-center justify-center gap-2 rounded-xl border border-[#DCD8CE] bg-white px-3 py-2 text-xs font-medium text-[#1C1B18] shadow-2xs transition hover:border-[#BDB8AC] hover:bg-[#FAF9F6]"
            >
              <Plus className="h-3.5 w-3.5" />
              <span>新建对话</span>
            </button>
          </div>

          {/* 历史会话区 */}
          <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-2">
            <div className="px-2 pb-1.5 text-[11px] font-medium text-[#8C877D]">
              历史会话（{sessions.length}）
            </div>
            {sessions.length === 0 ? (
              <p className="px-2 py-3 text-xs text-[#9B968C]">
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

          {/* 个人知识库面板 */}
          <div className="flex max-h-[36%] flex-col border-t border-[#E2DFD7] bg-[#ECEAE3]/70 p-3">
            <div className="mb-2 flex items-center justify-between">
              <span className="flex items-center gap-1.5 text-xs font-medium text-[#44413A]">
                <BookOpen className="h-3.5 w-3.5 text-[#7A756B]" />
                <span>知识库（{documents.length}）</span>
              </span>

              <input
                ref={fileInputRef}
                type="file"
                accept=".txt,.md,.pdf"
                onChange={handleFileChange}
                className="hidden"
              />
              <button
                onClick={() => fileInputRef.current?.click()}
                disabled={isUploading}
                className="flex items-center gap-1 rounded-lg border border-[#D5D1C8] bg-white px-2 py-1 text-[11px] font-medium text-[#1C1B18] transition hover:border-[#BDB8AC] disabled:opacity-60"
              >
                {isUploading ? (
                  <>
                    <Loader2 className="h-3 w-3 animate-spin" />
                    <span>向量化中...</span>
                  </>
                ) : (
                  <>
                    <Upload className="h-3 w-3" />
                    <span>上传资料</span>
                  </>
                )}
              </button>
            </div>

            {backendInfo.status === 'ok' && !backendInfo.embeddingConfigured && (
              <p className="mb-2 rounded-lg border border-amber-200 bg-amber-50 px-2 py-1.5 text-[11px] leading-relaxed text-amber-800">
                请先配置 Gemini Embedding Key 并重启后端，即可上传并向量化文档。
              </p>
            )}

            {uploadError && (
              <p className="mb-2 rounded-lg border border-rose-200 bg-rose-50 px-2 py-1.5 text-[11px] leading-relaxed text-rose-700">
                {uploadError}
              </p>
            )}

            <div className="flex-1 overflow-y-auto">
              {documents.length === 0 ? (
                <p className="py-1.5 text-[11px] leading-relaxed text-[#8C877D]">
                  支持 .md / .txt / .pdf。上传后提问，AI 会自动判断是否检索你的资料。
                </p>
              ) : (
                <div className="flex flex-col gap-1">
                  {documents.map((doc) => (
                    <div
                      key={doc.id}
                      className="group flex items-center justify-between rounded-lg bg-white/80 px-2 py-1.5 text-[11px] text-[#44413A]"
                    >
                      <div className="flex min-w-0 items-center gap-1.5">
                        <FileText className="h-3.5 w-3.5 shrink-0 text-[#8C877D]" />
                        <span className="truncate font-medium">
                          {doc.filename}
                        </span>
                        <span className="shrink-0 text-[10px] text-[#8C877D]">
                          {doc.chunk_count}块
                        </span>
                      </div>
                      <button
                        onClick={() => handleDeleteDoc(doc.id)}
                        title="删除文档"
                        className="ml-1 shrink-0 rounded p-0.5 text-[#9B968C] opacity-0 transition hover:bg-rose-50 hover:text-rose-600 group-hover:opacity-100"
                      >
                        <Trash2 className="h-3 w-3" />
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>

          {/* 阶段 4 新增：底部账号与累计 Token 统计栏 */}
          <div className="border-t border-[#E2DFD7] bg-[#ECEAE3] p-3">
            <div className="mb-2 flex items-center justify-between rounded-lg bg-white/80 px-2.5 py-1.5 text-[11px]">
              <span className="flex items-center gap-1.5 text-[#6B675E]">
                <Coins className="h-3.5 w-3.5 text-[#8C877D]" />
                <span>累计 Token</span>
              </span>
              <span
                title={`输入 ${formatTokenCount(usage.prompt_tokens)} / 输出 ${formatTokenCount(usage.completion_tokens)}`}
                className="font-medium text-[#1C1B18] tabular-nums"
              >
                {formatTokenCount(usage.total_tokens)}
              </span>
            </div>

            <div className="flex items-center justify-between gap-2 px-0.5">
              <div className="flex min-w-0 items-center gap-2">
                <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-[#1C1B18] text-xs font-medium text-[#F8F7F4] uppercase">
                  {user.username.slice(0, 1)}
                </div>
                <div className="min-w-0">
                  <div className="truncate text-xs font-medium text-[#1C1B18]">
                    {user.username}
                  </div>
                  <div className="text-[10px] text-[#8C877D]">
                    独立私有空间
                  </div>
                </div>
              </div>

              <button
                onClick={() => handleLogout('')}
                title="退出登录"
                className="flex shrink-0 items-center gap-1 rounded-lg border border-[#D5D1C8] bg-white px-2 py-1 text-[11px] text-[#57534A] transition hover:border-rose-300 hover:text-rose-600"
              >
                <LogOut className="h-3 w-3" />
                <span>退出</span>
              </button>
            </div>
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
              <span className="hidden shrink-0 rounded-full border border-[#E2DFD7] bg-white px-2 py-0.5 text-[11px] text-[#6B675E] sm:inline-block">
                Multi-Tool RAG
              </span>
            </div>

            <button
              onClick={handleRefresh}
              title="刷新后端连接、会话、知识库与 Token 统计"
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
              <div className="mt-14 flex flex-col items-center text-center">
                <h2 className="text-2xl font-semibold tracking-tight text-[#1C1B18]">
                  你好，{user.username}
                </h2>
                <p className="mt-2 max-w-md text-sm leading-relaxed text-[#6B675E]">
                  支持私有知识库混合检索、自主联网搜索与网页精读，以及 Markdown 代码高亮。左下角可随时上传你的
                  .md / .txt / .pdf 资料。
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
              messages.map((msg) => {
                const msgTokens =
                  (msg.prompt_tokens || 0) + (msg.completion_tokens || 0)
                return (
                  <div
                    key={msg.id}
                    className={`flex ${
                      msg.role === 'user' ? 'justify-end' : 'justify-start'
                    }`}
                  >
                    <div className="max-w-[85%]">
                      {msg.role === 'assistant' && msg.toolStatus && (
                        <div className="mb-2 flex items-center gap-1.5 rounded-xl border border-[#E7E4DC] bg-[#FAF9F6] px-3 py-1.5 text-xs text-[#6B675E]">
                          {msg.toolStatus.name === 'web_search' ||
                          msg.toolStatus.name === 'fetch_webpage' ? (
                            <Globe className="h-3.5 w-3.5 animate-pulse text-[#7A756B]" />
                          ) : (
                            <Search className="h-3.5 w-3.5 animate-pulse text-[#7A756B]" />
                          )}
                          <span className="truncate">
                            {msg.toolStatus.name === 'list_documents'
                              ? '正在查看知识库文档列表...'
                              : msg.toolStatus.name === 'web_search'
                                ? `正在联网搜索：${msg.toolStatus.detail || '最新资料'}...`
                                : msg.toolStatus.name === 'fetch_webpage'
                                  ? `正在读取网页正文：${msg.toolStatus.detail || ''}...`
                                  : `正在混合检索知识库：${msg.toolStatus.detail || '相关资料'}...`}
                          </span>
                        </div>
                      )}

                      {msg.role === 'assistant' && (
                        <SourcesCard sources={msg.sources} />
                      )}

                      <div
                        className={`rounded-2xl px-4 py-3 text-sm leading-7 break-words ${
                          msg.role === 'user'
                            ? 'whitespace-pre-wrap bg-[#1C1B18] text-[#F8F7F4]'
                            : msg.isError
                              ? 'whitespace-pre-wrap border border-rose-200 bg-rose-50 text-rose-800'
                              : 'border border-[#E7E4DC] bg-white text-[#1C1B18]'
                        }`}
                      >
                        {msg.role === 'assistant' && !msg.isError ? (
                          <>
                            <MarkdownRenderer content={msg.content} />
                            {msg.streaming && !msg.toolStatus && (
                              <span className="typing-cursor" />
                            )}
                          </>
                        ) : (
                          msg.content
                        )}
                      </div>

                      {msg.role === 'assistant' &&
                        !msg.streaming &&
                        msgTokens > 0 && (
                          <div className="mt-1 pl-1 text-[11px] text-[#9B968C] tabular-nums">
                            本轮消耗 {formatTokenCount(msgTokens)} tokens（输入{' '}
                            {formatTokenCount(msg.prompt_tokens)} · 输出{' '}
                            {formatTokenCount(msg.completion_tokens)}）
                          </div>
                        )}
                    </div>
                  </div>
                )
              })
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
              知识库 {documents.length} 份资料 · 混合 RAG + 联网搜索 · Markdown 代码高亮
            </p>
          </div>
        </footer>
      </div>
    </div>
  )
}
