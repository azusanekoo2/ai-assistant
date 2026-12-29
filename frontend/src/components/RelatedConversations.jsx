import { ChevronLeft, ChevronRight, Loader2, MessagesSquare } from 'lucide-react'
import { useState } from 'react'
import useReferences from '../useReferences'

const SIZE = 8

export default function RelatedConversations({ id, onOpen, onBack }) {
  const [offset, setOffset] = useState(0)
  const { result, loading, error, reload } = useReferences(id, offset, SIZE)
  return (
    <section aria-label="相关会话" className="flex min-h-0 flex-1 flex-col border-t border-[#383838]">
      <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 px-4 py-3 text-xs text-[#B4B4B4] md:px-6">
        <button type="button" onClick={onBack} className="inline-flex items-center gap-1 hover:text-white">
          <ChevronLeft className="h-3.5 w-3.5" />返回原文
        </button>
        {result && <span>{result.total} 个会话 · {result.questions} 次选用 · {result.answers} 条回答引用</span>}
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto px-4 pb-3 md:px-6" key={offset}>
        {loading && <Loader2 role="status" aria-label="核对会话" className="mx-auto mt-8 h-5 w-5 animate-spin text-[#AFAFAF]" />}
        {error && (
          <div role="alert" className="mt-8 text-center text-sm text-[#B4B4B4]">
            暂时无法获取相关会话，<button type="button" className="underline" onClick={reload}>重试</button>
          </div>
        )}
        {result && !result.sessions.length && (
          <p className="mt-8 text-center text-sm text-[#B4B4B4]">
            {offset ? '这些记录已更新，请返回上一页。' : '还没有会话选用或引用这份资料。'}
          </p>
        )}
        {result?.sessions.length > 0 && (
          <p className="mb-3 text-xs leading-relaxed text-[#B4B4B4]">
            {onOpen ? '选择会话，定位到最近一次选用或引用这份资料的消息。' : '本轮回复结束后可以跳转到相关会话。'}
          </p>
        )}
        {result?.sessions.map((item) => (
          <button type="button" key={item.id} disabled={!onOpen} onClick={() => onOpen(item)}
            className="mb-2 flex w-full items-center gap-3 rounded-2xl border border-[#383838] bg-[#272727] px-3.5 py-3 text-left hover:bg-[#343434] disabled:opacity-60">
            <MessagesSquare className="h-4 w-4 shrink-0 text-[#B4B4B4]" />
            <span className="min-w-0 flex-1">
              <span className="block truncate text-sm font-medium text-[#ECECEC]">{item.title}</span>
              <span className="mt-1 block text-xs leading-relaxed text-[#B4B4B4]">
                {new Date(item.last_used_at).toLocaleDateString('zh-CN')} · 选用 {item.questions} 次 · 引用 {item.answers} 条
              </span>
            </span>
            <ChevronRight className="h-4 w-4 shrink-0 text-[#B4B4B4]" />
          </button>
        ))}
      </div>
      {(offset > 0 || result?.has_more) && (
        <div className="flex items-center justify-between border-t border-[#383838] px-5 py-3 text-xs text-[#B4B4B4]">
          <button type="button" disabled={!offset || loading} onClick={() => setOffset(offset - SIZE)} className="p-1 disabled:opacity-40">上一页会话</button>
          <span>第 {offset / SIZE + 1} 页</span>
          <button type="button" disabled={!result?.has_more} onClick={() => setOffset(offset + SIZE)} className="p-1 disabled:opacity-40">下一页会话</button>
        </div>
      )}
    </section>
  )
}
