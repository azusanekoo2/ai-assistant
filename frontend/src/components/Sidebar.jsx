import {
  FileText,
  Loader2,
  LogOut,
  MessageSquare,
  PanelLeftClose,
  Search,
  SquarePen,
  Trash2,
  Upload,
  X,
} from 'lucide-react'

function formatTokenCount(num) {
  return Number(num || 0).toLocaleString('zh-CN')
}

/** 左侧暗色导航栏（会话搜索、历史列表、文档资料、账号与 Token 用量） */
export default function Sidebar({
  user,
  usage,
  sessions,
  currentSessionId,
  sessionQuery,
  isSearchingSessions,
  documents,
  isUploading,
  uploadNotice,
  backendInfo,
  fileInputRef,
  onClose,
  onNewChat,
  onSearchChange,
  onSelectSession,
  onDeleteSession,
  onFileChange,
  onDeleteDoc,
  onLogout,
}) {
  return (
    <aside className="fixed inset-y-0 left-0 z-30 flex w-[260px] shrink-0 flex-col bg-[#171717] md:static">
      {/* 顶行：收起侧边栏按钮放在侧边栏内部 */}
      <div className="flex h-13 items-center justify-between px-3">
        <button
          type="button"
          onClick={onClose}
          title="收起侧边栏"
          className="rounded-lg p-2 text-[#B4B4B4] transition-colors hover:bg-[#2F2F2F] hover:text-white"
        >
          <PanelLeftClose className="h-4.5 w-4.5" />
        </button>
        <button
          type="button"
          onClick={onNewChat}
          title="新对话"
          className="rounded-lg p-2 text-[#B4B4B4] transition-colors hover:bg-[#2F2F2F] hover:text-white"
        >
          <SquarePen className="h-4.5 w-4.5" />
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
            placeholder="搜索对话"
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
                  onClick={() => onSelectSession(session.id)}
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
                    onClick={(e) => onDeleteSession(e, session.id)}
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
            onChange={onFileChange}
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

        {uploadNotice?.name && (
          <p role="status" className="mb-2 break-all rounded-lg bg-[#242424] px-2.5 py-2 text-xs text-[#D4D4D4]">
            内容已存在，已复用「{uploadNotice.name}」的索引。
          </p>
        )}
        {uploadNotice?.error && (
          <p className="mb-2 rounded-lg bg-rose-500/10 px-2.5 py-2 text-xs text-rose-300">
            {uploadNotice.error}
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
                    onClick={() => onDeleteDoc(doc.id)}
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
