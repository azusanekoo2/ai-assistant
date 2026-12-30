import { useLayoutEffect, useRef } from 'react'
import { Highlight } from './LibraryControls'
import DocumentSection from './DocumentSection'
import {
  Loader2,
  LogOut,
  MessageSquare,
  PanelLeftClose,
  Search,
  SquarePen,
  MoreHorizontal,
  Pin,
  X,
} from 'lucide-react'

function formatTokenCount(num) {
  return Number(num || 0).toLocaleString('zh-CN')
}

/** 左侧暗色导航栏（会话搜索、历史列表、文档资料、账号与 Token 用量） */
export default function Sidebar({
  user,
  usage,
  sessionList,
  currentSessionId,
  backendInfo,
  library,
  onClose,
  onNewChat,
  onSelectSession,
  onManageSession,
  onLogout,
}) {
  const { visible: sessions, query: sessionQuery, loading, search: onSearchChange,
    error, failedMore, hasMore, loadingMore, retry, loadMore } = sessionList
  const list = useRef(null)
  const keyboardPage = useRef(null)
  const showMore = (event) => {
    if (!event.detail) keyboardPage.current = { index: sessions.length, list: list.current }
    loadMore()
  }
  useLayoutEffect(() => {
    if (loadingMore || !keyboardPage.current) return
    const before = keyboardPage.current
    keyboardPage.current = null
    if (list.current !== before.list || loading || error) return
    if (document.activeElement === document.body || document.activeElement === list.current.lastElementChild) {
      list.current.querySelectorAll('[data-session-id] > button:first-child')[before.index]?.focus()
    }
  }, [loadingMore, loading, error, sessions])

  const retryNotice = (
    <p role="alert" className="mb-1 px-2.5 py-2 text-xs text-amber-200">
      获取对话失败，<button type="button" className="underline" onClick={retry}>重试</button>
    </p>
  )
  return (
    <aside className="fixed inset-y-0 left-0 z-30 flex w-[260px] shrink-0 flex-col bg-[#171717] md:static">
      {/* 顶行：收起侧边栏按钮放在侧边栏内部 */}
      <div className="flex h-13 items-center justify-between px-3">
        <button
          type="button"
          onClick={onNewChat}
          title="新对话"
          className="rounded-lg p-2 text-[#B4B4B4] transition-colors hover:bg-[#2F2F2F] hover:text-white"
        >
          <SquarePen className="h-4.5 w-4.5" />
        </button>
        <button
          type="button"
          onClick={onClose}
          title="收起侧边栏"
          className="rounded-lg p-2 text-[#B4B4B4] transition-colors hover:bg-[#2F2F2F] hover:text-white"
        >
          <PanelLeftClose className="h-4.5 w-4.5" />
        </button>
      </div>

      {/* 会话搜索框 */}
      <div className="px-2.5 pb-2">
        <div className="flex items-center gap-2 rounded-lg border border-[#2B2B2B] bg-[#212121] px-2.5 py-1.5 transition-colors focus-within:border-[#4A4A4A]">
          <Search className="h-3.5 w-3.5 shrink-0 text-[#8E8E8E]" />
          <input
            type="text"
            value={sessionQuery}
            onChange={(e) => onSearchChange(e.target.value)}
            placeholder="搜索对话" aria-label="搜索对话"
            className="w-full min-w-0 bg-transparent text-xs text-[#ECECEC] placeholder-[#7A7A7A] focus:outline-none"
          />
          {sessionQuery && (
            <button
              type="button"
              onClick={() => onSearchChange('')}
              title="清空搜索"
              className="shrink-0 rounded p-0.5 text-[#8E8E8E] transition-colors hover:text-white"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
      </div>

      {/* 历史会话列表 */}
      <div role="region" aria-label="会话列表" ref={list} key={`${sessionList.position}:${sessionQuery.trim()}`}
        className="min-h-0 flex-1 overflow-y-auto px-2 pb-3">
        <div className="flex items-center justify-between px-2.5 pt-1 pb-2 text-xs font-medium text-[#8E8E8E]">
          <span>{sessionQuery.trim() ? '搜索结果' : '对话记录'}</span>
          {loading && (
            <Loader2 className="h-3 w-3 animate-spin text-[#8E8E8E]" />
          )}
        </div>
        {error && !failedMore && retryNotice}
        {loading && !sessions.length ? (
          <p role="status" className="px-2.5 py-2 text-xs text-[#9B9B9B]">
            {sessionQuery.trim() ? '正在搜索…' : '正在加载…'}
          </p>
        ) : sessions.length === 0 ? !error && (
          <p className="px-2.5 py-2 text-xs text-[#7A7A7A]">
            {sessionQuery.trim() ? '未找到相关对话' : '暂无对话记录'}
          </p>
        ) : (
          <div className="space-y-0.5">
            {sessions.map((session) => {
              const active = session.id === currentSessionId
              return (
                <div
                  key={session.id} data-session-id={session.id}
                  className={`group flex cursor-pointer items-center justify-between rounded-lg px-2.5 py-2 text-sm transition-colors ${
                    active
                      ? 'bg-[#2F2F2F] text-white'
                      : 'text-[#DCDCDC] hover:bg-[#242424]'
                  }`}
                >
                  <button type="button" onClick={() => onSelectSession(session)}
                    aria-current={active ? 'true' : undefined}
                    className="flex min-w-0 flex-1 items-center gap-2 text-left">
                    {session.pinned ? (
                      <Pin aria-label="已置顶" className="h-3.5 w-3.5 shrink-0 text-[#D4D4D4]" />
                    ) : <MessageSquare className="h-3.5 w-3.5 shrink-0 text-[#8E8E8E]" />}
                    <span className="min-w-0 flex-1">
                      <span id={`session-label-${session.id}`} className="block truncate"><Highlight text={session.title} term={sessionQuery.trim()} /></span>
                      {sessionQuery.trim() && session.excerpt && (
                        <span className="mt-1 line-clamp-2 break-all text-xs leading-relaxed text-[#B4B4B4]">
                          <Highlight text={session.excerpt} term={sessionQuery.trim()} />
                        </span>
                      )}
                    </span>
                  </button>
                  <button
                    type="button"
                    onClick={() => onManageSession(session)}
                    title="管理对话"
                    aria-label="管理对话" aria-describedby={`session-label-${session.id}`}
                    className="ml-1 shrink-0 rounded-md p-1 text-[#B4B4B4] transition-opacity hover:bg-white/10 hover:text-white group-hover:opacity-100 focus-visible:opacity-100 md:opacity-0"
                  >
                    <MoreHorizontal className="h-4 w-4" />
                  </button>
                </div>
              )
            })}
          </div>
        )}
        <span className="sr-only" role="status">{sessions.length ? `已显示 ${sessions.length} 条对话` : ''}</span>
        {failedMore && retryNotice}
        {hasMore && !error && (
          <button type="button" onClick={showMore} disabled={loading || loadingMore}
            className="mt-1 w-full rounded-lg py-2.5 text-xs text-[#B4B4B4] hover:bg-[#242424] hover:text-white disabled:opacity-60">
            {loadingMore ? '加载中…' : '加载更多对话'}
          </button>
        )}
      </div>

      <DocumentSection library={library} backendInfo={backendInfo} />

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
            onClick={() => onLogout('')}
            title="退出登录"
            className="flex shrink-0 items-center gap-1 rounded-md px-2 py-1 text-xs text-[#9B9B9B] transition-colors hover:bg-[#2F2F2F] hover:text-white"
          >
            <LogOut className="h-3.5 w-3.5" />
            <span>退出</span>
          </button>
        </div>
      </div>
    </aside>
  )
}
