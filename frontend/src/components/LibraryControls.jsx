import useReferences from '../useReferences'
import { useEffect, useRef, useState } from 'react'
import { Loader2, Search, Upload, X } from 'lucide-react'

export const iconButton = 'shrink-0 rounded-lg p-2 text-[#B4B4B4] hover:bg-[#383838] hover:text-white disabled:cursor-not-allowed disabled:opacity-40'
export const primary = 'inline-flex items-center justify-center gap-1.5 rounded-full bg-white px-4 py-2 text-sm font-medium text-[#171717] hover:bg-[#DCDCDC] disabled:cursor-not-allowed disabled:bg-[#383838] disabled:text-[#9B9B9B]'

export function UploadButton({ library, className }) {
  const input = useRef(null)
  return (
    <>
      <input
        ref={input} type="file" multiple accept=".txt,.md,.pdf" className="hidden"
        onChange={(e) => {
          library.queue.add(Array.from(e.target.files || []), library.keywordOnly)
          e.target.value = ''
        }}
      />
      <button type="button" onClick={() => input.current?.click()} className={className}>
        <Upload className="h-3.5 w-3.5" />{library.keywordOnly ? '关键词导入' : '上传'}
      </button>
    </>
  )
}

export function Modal({ children, className, titleId, onClose }) {
  const ref = useRef(null)
  useEffect(() => {
    const element = ref.current
    element.showModal()
    return () => element.close()
  }, [])
  return (
    <dialog
      ref={ref} aria-labelledby={titleId} onCancel={(e) => { e.preventDefault(); e.stopPropagation(); onClose() }}
      onClick={(e) => {
        if (e.target !== ref.current) return
        const rect = ref.current.getBoundingClientRect()
        if (e.clientX < rect.left || e.clientX > rect.right || e.clientY < rect.top || e.clientY > rect.bottom) onClose()
      }}
      className={`m-auto overflow-clip border border-[#3A3A3A] bg-[#212121] p-0 text-[#ECECEC] shadow-2xl backdrop:bg-black/65 ${className}`}
    >
      {children}
    </dialog>
  )
}

export function RemoveDialog({ library }) {
  const [busy, setBusy] = useState(false)
  const [acknowledged, setAcknowledged] = useState(null)
  const [conflict, setConflict] = useState(false)
  const doc = library.removing
  const { result, loading, error, reload } = useReferences(doc.id, 0, 3)
  const revision = result?.bookmark_revision
  const needsReview = result?.bookmark_count > 0 && acknowledged !== revision
  const close = () => { if (!busy) library.confirmRemoval(null) }
  const remove = async () => {
    if (busy || loading || needsReview) return
    setBusy(true)
    const done = await library.remove(doc.id, revision)
    if (done === false) {
      setAcknowledged(null)
      setConflict(true)
      reload()
    }
    setBusy(false)
  }
  return (
    <Modal className="w-[384px] max-w-[92vw] rounded-2xl" titleId="remove-document" onClose={close}>
      <div className="max-h-[85dvh] space-y-4 overflow-y-auto p-6">
        <h2 id="remove-document" className="text-[22px] font-semibold">删除文档？</h2>
        <p className="break-all text-sm leading-relaxed text-[#D4D4D4]">
          将删除「{doc.filename}」及其全部索引。历史对话中的引用片段会保留，原文链接会失效。
        </p>
        <div aria-live="polite" className="rounded-xl bg-[#2C2C2C] px-3.5 py-3 text-xs leading-relaxed text-[#B4B4B4]">
          {loading && '正在核对历史会话…'}
          {error && (
            <span className="text-amber-200">
              无法核对使用记录。<button type="button" className="underline" onClick={reload} disabled={busy}>重新检查</button>
            </span>
          )}
          {result?.group_count > 0 && (
            <p className="mb-1.5 text-[#ECECEC]">将同时从 {result.group_count} 个资料组中移除。</p>
          )}
          {result && (result.total ? (
            <>
              <div className="font-medium text-[#ECECEC]">{result.total} 个会话使用过这份资料</div>
              <div>已选用 {result.questions} 次 · {result.answers} 条回答引用</div>
              <ul className="mt-2 space-y-1 border-t border-white/10 pt-2">
                {result.sessions.map((s) => <li key={s.id} className="truncate" title={s.title}>{s.title}</li>)}
              </ul>
              {result.has_more && <div className="mt-1">另有 {result.total - result.sessions.length} 个会话</div>}
            </>
          ) : '已保存的会话中未发现选用或引用记录')}
        </div>
        {conflict && <p role="alert" className="text-sm text-amber-200">收藏已变化，请重新核对后再删除。</p>}
        {result?.bookmark_count > 0 && (
          <label className="flex items-start gap-2 text-sm leading-relaxed text-amber-200">
            <input type="checkbox" className="mt-1 h-4 w-4 shrink-0 accent-white" checked={!needsReview}
              disabled={busy} onChange={(e) => setAcknowledged(e.target.checked ? revision : null)} />
            同时删除这份资料的 {result.bookmark_count} 条收藏和 {result.note_count} 条备注
          </label>
        )}
        {library.error && <p role="alert" className="text-sm text-rose-300">{library.error}</p>}
        <div className="flex justify-end gap-2">
          <button type="button" disabled={busy} onClick={close} className="rounded-full px-4 py-2 text-sm hover:bg-[#383838]">取消</button>
          <button type="button" disabled={busy || loading || needsReview || (conflict && !!error)} className="inline-flex items-center gap-1 rounded-full bg-red-600 disabled:cursor-not-allowed disabled:opacity-50 px-4 py-2 text-sm text-white hover:bg-red-500" onClick={remove}>
            {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}确认删除
          </button>
        </div>
      </div>
    </Modal>
  )
}

export function SearchField({ value, onChange, label, maxLength = 120, autoFocus = false }) {
  return (
    <div className="flex items-center gap-2 rounded-xl border border-[#383838] bg-[#262626] px-3 py-2.5 focus-within:border-[#757575]">
      <Search className="h-4 w-4 shrink-0 text-[#9B9B9B]" />
      <input
        aria-label={label} placeholder={label} maxLength={maxLength} autoFocus={autoFocus} type="text"
        value={value} onChange={(e) => onChange(e.target.value)}
        className="w-full min-w-0 bg-transparent text-sm text-[#ECECEC] placeholder-[#9B9B9B] focus:outline-none"
      />
      {value && (
        <button type="button" onClick={() => onChange('')} aria-label={`清空${label}`} className="rounded text-[#B4B4B4] hover:text-white">
          <X className="h-4 w-4" />
        </button>
      )}
    </div>
  )
}

export function Highlight({ text, term }) {
  const terms = (Array.isArray(term) ? term : [term]).filter(Boolean)
  if (!terms.length) return text
  const escaped = terms.map((term) => term.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|')
  return text.split(new RegExp(`(${escaped})`, 'gi')).map((part, i) => (
    i % 2 ? <mark key={i} className="rounded-sm bg-amber-300/20 text-amber-100">{part}</mark> : part
  ))
}

export function fileMeta(doc) {
  const size = doc.file_size
  const units = size >= 1048576 ? `${(size / 1048576).toFixed(1)} MB`
    : size >= 1024 ? `${Math.ceil(size / 1024)} KB` : `${size} B`
  return `${doc.chunk_count} 个片段 · ${units}${doc.index_mode === 'keyword' ? ' · 关键词' : ''}`
}
