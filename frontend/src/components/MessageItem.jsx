import { Globe, Search, Wrench } from 'lucide-react'
import { libraryEvidence, scopeLabel } from '../documentScope'
import ApprovalCard from './ApprovalCard'
import { lazy, Suspense } from 'react'
import SourcesCard from './SourcesCard'
import TracePanel from './TracePanel'

const MarkdownRenderer = lazy(() => import('./MarkdownRenderer'))

function formatTokenCount(num) {
  return Number(num || 0).toLocaleString('zh-CN')
}

/** 单条对话消息渲染（用户右对齐胶囊 / 助手 Trace + 审批卡片 + Markdown + 引用卡片 + Token 脚标） */
export default function MessageItem({ msg, located, onResolveApproval, onReadSource, onRestore }) {
  const location = located ? 'rounded-2xl bg-[#2B3036] p-3 ring-1 ring-inset ring-[#63768E]' : ''
  const finish = msg.finishStatus || msg.trace?.finish_status
  const promptId = msg.promptId ?? msg.trace?.parent_message_id
  const msgTokens = (msg.prompt_tokens || 0) + (msg.completion_tokens || 0)

  if (msg.role === 'user') {
    return (
      <div data-history-message={msg.id} aria-current={located ? 'location' : undefined} className={`flex flex-col items-end gap-1.5 ${location}`}>
        {msg.trace?.library_only === true && (
          <span className="pr-2 text-xs text-[#B4B4B4]">仅查全部资料</span>
        )}
        {msg.document_scope?.length > 0 && (
          <span className="max-w-[80%] truncate pr-2 text-xs text-[#B4B4B4]" title={msg.document_scope.map((d) => d.filename).join('、')}>
            {scopeLabel(msg.document_scope)}
          </span>
        )}
        <div className="max-w-[78%] rounded-3xl bg-[#2F2F2F] px-4.5 py-3 text-[15px] leading-[1.7] whitespace-pre-wrap break-words text-[#ECECEC]">
          {msg.content}
        </div>
      </div>
    )
  }

  const evidence = libraryEvidence(msg)
  return (
    <div data-history-message={msg.id} aria-current={located ? 'location' : undefined} className={`min-w-0 ${location}`}>
      <TracePanel trace={msg.trace} streaming={msg.streaming} />

      <ApprovalCard key={msg.pendingApproval?.approval_id} approval={msg.pendingApproval} onResolve={onResolveApproval} />

      {msg.toolStatus && (
        <div className="mb-2.5 flex items-center gap-2 text-xs text-[#9B9B9B]">
          {msg.toolStatus.name === 'web_search' ||
          msg.toolStatus.name === 'fetch_webpage' ? (
            <Globe className="h-3.5 w-3.5" />
          ) : msg.toolStatus.name?.startsWith('mcp_') ? (
            <Wrench className="h-3.5 w-3.5" />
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
                  : msg.toolStatus.name?.startsWith('mcp_')
                    ? `正在执行 MCP 工具：${msg.toolStatus.name.replace(/^mcp_/, '').replace('__', ' / ')}`
                    : `正在检索文档：${msg.toolStatus.detail || '相关内容'}`}
          </span>
        </div>
      )}

      <SourcesCard sources={msg.sources} onRead={onReadSource} />
      {evidence && <p role="status" className="mb-2 text-xs leading-relaxed text-amber-200/85">{evidence}</p>}

      {msg.content && (
        <div className="min-w-0">
          <Suspense fallback={<p className="whitespace-pre-wrap break-words text-[15px]">{msg.content}</p>}>
            <MarkdownRenderer content={msg.content} />
          </Suspense>
        </div>
      )}
      {msg.streaming && !msg.toolStatus && msg.pendingApproval?.status !== 'pending' && (
        <span className="typing-cursor" />
      )}
      {finish && (
        <div role={finish === 'failed' ? 'alert' : 'status'}
          className={`mt-2 flex flex-wrap items-center gap-2 text-sm ${finish === 'failed' ? 'text-rose-300' : 'text-[#B4B4B4]'}`}>
          <span>{finish === 'failed' ? msg.errorMessage || msg.trace?.finish_message || '这条回复未能完成' : '已停止生成'}</span>
          {promptId && onRestore && (
            <button type="button" onClick={() => onRestore(promptId)}
              className="text-xs text-[#ECECEC] underline underline-offset-2">重新编辑问题</button>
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
}
