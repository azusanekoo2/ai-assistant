import { Globe, Search, Wrench } from 'lucide-react'
import ApprovalCard from './ApprovalCard'
import { lazy, Suspense } from 'react'
import SourcesCard from './SourcesCard'
import TracePanel from './TracePanel'

const MarkdownRenderer = lazy(() => import('./MarkdownRenderer'))

function formatTokenCount(num) {
  return Number(num || 0).toLocaleString('zh-CN')
}

/** 单条对话消息渲染（用户右对齐胶囊 / 助手 Trace + 审批卡片 + Markdown + 引用卡片 + Token 脚标） */
export default function MessageItem({ msg, onResolveApproval, onReadSource }) {
  const msgTokens = (msg.prompt_tokens || 0) + (msg.completion_tokens || 0)

  if (msg.role === 'user') {
    return (
      <div data-history-message={msg.id} className="flex flex-col items-end gap-1.5">
        {msg.document_scope?.length > 0 && (
          <span className="max-w-[80%] truncate pr-2 text-xs text-[#B4B4B4]" title={msg.document_scope.map((d) => d.filename).join('、')}>
            {msg.document_scope.length === 1 ? `仅查 ${msg.document_scope[0].filename}` : `仅查 ${msg.document_scope.length} 份资料`}
          </span>
        )}
        <div className="max-w-[78%] rounded-3xl bg-[#2F2F2F] px-4.5 py-3 text-[15px] leading-[1.7] whitespace-pre-wrap break-words text-[#ECECEC]">
          {msg.content}
        </div>
      </div>
    )
  }

  return (
    <div data-history-message={msg.id} className="min-w-0">
      <TracePanel trace={msg.trace} streaming={msg.streaming} />

      <ApprovalCard approval={msg.pendingApproval} onResolve={onResolveApproval} />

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

      {msg.isError ? (
        <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-sm text-rose-300">
          {msg.content}
        </div>
      ) : (
        <div className="min-w-0">
          <Suspense fallback={<p className="whitespace-pre-wrap break-words text-[15px]">{msg.content}</p>}>
            <MarkdownRenderer content={msg.content} />
          </Suspense>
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
}
