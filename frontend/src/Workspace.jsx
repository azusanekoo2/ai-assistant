import useDocuments from './useDocuments'
import useChatTurn from './useChatTurn'
import useConversationHistory from './useConversationHistory'
import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import {
  ArrowDown, Loader2, PanelLeft,
  SquarePen,
} from 'lucide-react'
import {
  deleteSession,
  fetchCurrentUser,
  fetchSessions,
} from './api/chat'
import MessageItem from './components/MessageItem'
import Sidebar from './components/Sidebar'
import { RemoveDialog } from './components/LibraryControls'
import Composer from './components/Composer'

const Library = lazy(() => import('./components/Library'))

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

export default function Workspace({ initial, backendInfo, handleRefresh, handleLogout }) {
  const { user } = initial
  const [usage, setUsage] = useState(initial.usage || EMPTY_USAGE)
  const [sessions, setSessions] = useState(initial.sessions)
  const [sessionQuery, setSessionQuery] = useState('')
  const [isSearchingSessions, setIsSearchingSessions] = useState(false)
  const library = useDocuments(initial, backendInfo)
  const editor = useRef(null)
  const [sidebarOpen, setSidebarOpen] = useState(() =>
    typeof window !== 'undefined' ? window.innerWidth >= 768 : true,
  )

  const [chatMode, setChatMode] = useState('fast')
  const abortControllerRef = useRef(null)
  const history = useConversationHistory(initial, library, abortControllerRef, setSidebarOpen)
  const { currentSession, input, setInput, messages, selectSession, older, newer, targetId } = history
  const currentSessionId = currentSession?.id ?? null
  const locked = history.state !== 'ready'
  const handleNewChat = () => history.newChat()
  const [sessionRevision, setSessionRevision] = useState(0)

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

  // 会话搜索防抖：同时匹配标题与历史消息正文
  useEffect(() => {
    if (!user) return
    const controller = new AbortController()
    const timer = setTimeout(async () => {
      setIsSearchingSessions(true)
      try {
        const list = await fetchSessions(sessionQuery, controller.signal)
        if (!controller.signal.aborted) setSessions(list)
      } catch {
        // 401 已由全局拦截处理
      } finally {
        if (!controller.signal.aborted) setIsSearchingSessions(false)
      }
    }, 200)

    return () => {
      controller.abort()
      clearTimeout(timer)
    }
  }, [sessionQuery, user, sessionRevision])

  const handleDeleteSession = async (e, sessionId) => {
    e.stopPropagation()
    try {
      await deleteSession(sessionId)
      initial.identity.throwIfAborted()
      const remaining = sessions.filter((item) => item.id !== sessionId)
      history.forgetDraft(sessionId)
      setSessions((prev) => prev.filter((item) => item.id !== sessionId))
      setSessionRevision((n) => n + 1)

      fetchCurrentUser()
        .then((me) => setUsage(me.usage || EMPTY_USAGE))
        .catch(() => {})

      if (history.isActive(sessionId)) {
        if (remaining.length > 0) {
          await selectSession(remaining[0], { discard: true })
        } else {
          history.newChat({ discard: true })
        }
      }
    } catch (err) {
      if (err.name !== 'AbortError') alert(`删除失败：${err.message}`)
    }
  }

  const { streaming: isStreaming, send: handleSend, stop: handleStop, approve } = useChatTurn({
    history, library, streamRef: abortControllerRef, mode: chatMode, onUsage: setUsage,
    onSession: (session) => {
      setSessionRevision((n) => n + 1)
      upsertSessionToTop(session)
    },
  })

  const canRestore = (msg) => !targetId && !input && !isStreaming && (msg.finishStatus || msg.trace?.finish_status) &&
    messages.some((item) => item.role === 'user' && item.id === (msg.promptId ?? msg.trace?.parent_message_id))

  const restoreQuestion = (id) => {
    const prompt = messages.find((msg) => msg.role === 'user' && msg.id === id)
    if (!prompt || isStreaming || input) return
    library.setScope(prompt.document_scope || [])
    setInput(prompt.content)
    requestAnimationFrame(() => editor.current?.focus())
  }

  const applyScope = (docs) => {
    library.setScope(docs)
    library.close()
    if (window.innerWidth < 768) setSidebarOpen(false)
    requestAnimationFrame(() => editor.current?.focus())
  }

  const prompts = library.focus?.mode === 'chunk'
    ? ['解释这段原文的意思', '列出这一段里的数字和对应要求', '把这段文字改写成更简明的要点']
    : library.scope.length
      ? ['概括所选资料的要点，注明出处', '整理资料中的数字、日期和对应要求', '列出所选资料涵盖的主题']
      : SAMPLE_PROMPTS
  const suggest = (prompt) => {
    if (!library.scope.length) return handleSend(prompt)
    if (library.missing || input.trim()) return editor.current?.focus()
    // 概览会把抽取的原文发给对话模型。先展示范围，再由用户检查、编辑和发送。
    if (!library.focus && library.focusLimit) library.setFocus({ mode: 'overview' })
    setInput(prompt)
    editor.current?.focus()
  }

  return (
    <div className="flex h-dvh bg-[#212121] text-[#ECECEC]">
      {library.panel && (
        <Suspense fallback={null}>
          <Library library={{
            ...library, locked: locked || Boolean(targetId),
            openConversation: isStreaming ? null : (item) => {
              library.close()
              selectSession(item, { target: item.last_message_id })
            },
          }} onApply={applyScope} backendInfo={backendInfo} />
        </Suspense>
      )}
      {library.removing && <RemoveDialog library={library} />}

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
          library={library}
          backendInfo={backendInfo}
          onClose={() => setSidebarOpen(false)}
          onNewChat={handleNewChat}
          onSearchChange={setSessionQuery}
          onSelectSession={(item) => selectSession(item, { target: sessionQuery.trim() ? item.match_id : null })}
          onDeleteSession={handleDeleteSession}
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
              className="shrink-0 whitespace-nowrap rounded-lg bg-rose-500/15 px-2.5 py-1 text-xs font-medium text-rose-300 hover:bg-rose-500/25"
            >
              服务未连接，点击重试
            </button>
          )}
          {backendInfo.status === 'no_key' && (
            <button
              type="button"
              onClick={handleRefresh}
              className="shrink-0 whitespace-nowrap rounded-lg bg-amber-500/15 px-2.5 py-1 text-xs font-medium text-amber-300 hover:bg-amber-500/25"
            >
              未配置模型密钥
            </button>
          )}
        </header>

        <div className="relative min-h-0 flex-1">
          <main ref={history.scroller} onScroll={history.trackPosition}
            className="h-full overflow-y-auto px-4 py-6 [overflow-anchor:none]">
            <div ref={history.content} className="mx-auto flex max-w-3xl flex-col gap-7">
              {older.cursor && (
                <button type="button" onClick={history.loadOlder} disabled={older.status === 'loading'}
                  className="self-center rounded-full border border-[#424242] px-3.5 py-2 text-xs text-[#B4B4B4] hover:bg-[#2F2F2F] disabled:opacity-50">
                  {older.status === 'loading' ? '正在加载…' : older.status === 'error' ? '加载失败，点击重试' : '加载更早的消息'}
                </button>
              )}
              {locked ? (
                <div role={history.state === 'loading' ? 'status' : 'alert'} className="mt-16 flex flex-col items-center gap-3 text-center text-sm text-[#B4B4B4]">
                  {history.state === 'loading' ? (
                    <><Loader2 className="h-5 w-5 animate-spin" />正在加载对话</>
                  ) : history.state === 'missing' ? (
                    <>对话不存在或已删除<button type="button" className="underline" onClick={handleNewChat}>开始新对话</button></>
                  ) : (
                    <>加载对话失败<button type="button" className="underline" onClick={() => selectSession(currentSession, { target: targetId })}>重新加载对话</button></>
                  )}
                </div>
              ) : messages.length === 0 ? (
                <div className="mt-16 flex flex-col items-center text-center">
                  <h2 className="text-[22px] font-semibold tracking-tight text-white">
                    有什么可以帮你的，{user.username}？
                  </h2>

                  <div className="mt-7 grid w-full max-w-2xl gap-2.5 sm:grid-cols-3">
                    {prompts.map((prompt) => (
                      <button
                        key={prompt}
                        type="button"
                        onClick={() => suggest(prompt)}
                        disabled={library.missing || Boolean(input.trim())}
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
                    located={msg.id === targetId}
                    msg={msg}
                    onReadSource={library.open}
                    onResolveApproval={approve}
                    onRestore={canRestore(msg) ? restoreQuestion : null}
                  />
                ))
              )}
              {newer.cursor && (
                <button type="button" onClick={history.loadNewer} disabled={newer.status === 'loading'}
                  className="self-center rounded-full border border-[#424242] px-3.5 py-2 text-xs text-[#B4B4B4] hover:bg-[#2F2F2F] disabled:opacity-50">
                  {newer.status === 'loading' ? '正在加载…' : newer.status === 'error' ? '加载失败，点击重试' : '加载后续消息'}
                </button>
              )}
            </div>
          </main>
          {history.away && !targetId && (
            <button type="button" title="回到最新消息" onClick={history.toBottom}
              className="absolute bottom-2 left-1/2 -translate-x-1/2 rounded-full border border-[#515151] bg-[#2F2F2F] p-2 shadow hover:bg-[#383838]">
              <ArrowDown className="h-4 w-4" />
            </button>
          )}
        </div>

        {targetId ? (
          <footer className="mx-auto flex w-full max-w-3xl flex-wrap items-center justify-between gap-2 border-t border-[#383838] px-4 py-3 text-xs text-[#B4B4B4]">
            <button type="button" disabled={locked} onClick={history.locateTarget}
              className="rounded-full border border-[#4A4A4A] px-3 py-2 hover:bg-[#303030] disabled:opacity-50">定位到原消息</button>
            <button type="button" onClick={() => selectSession(currentSession)}
              className="rounded-full bg-[#ECECEC] px-3 py-2 font-medium text-[#171717] hover:bg-white">回到最新对话</button>
          </footer>
        ) : (
          <Composer
            editor={editor} input={input} setInput={setInput}
            mode={chatMode} setMode={setChatMode} streaming={isStreaming} locked={locked}
            onSend={handleSend} onStop={handleStop} library={library}
          />
        )}
      </div>
    </div>
  )
}
