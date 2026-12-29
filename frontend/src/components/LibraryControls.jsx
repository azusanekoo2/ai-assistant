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
      ref={ref} aria-labelledby={titleId} onCancel={(e) => { e.preventDefault(); onClose() }}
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
  const doc = library.removing
  const close = () => { if (!busy) library.confirmRemoval(null) }
  return (
    <Modal className="w-[384px] max-w-[92vw] rounded-2xl" titleId="remove-document" onClose={close}>
      <div className="max-h-[85dvh] space-y-4 overflow-y-auto p-6">
        <h2 id="remove-document" className="text-[22px] font-semibold">删除文档？</h2>
        <p className="break-all text-sm leading-relaxed text-[#D4D4D4]">
          将删除「{doc.filename}」及其全部索引。历史对话中引用的片段会保留。
        </p>
        {library.error && <p role="alert" className="text-sm text-rose-300">{library.error}</p>}
        <div className="flex justify-end gap-2">
          <button type="button" disabled={busy} onClick={close} className="rounded-full px-4 py-2 text-sm hover:bg-[#383838]">取消</button>
          <button type="button" disabled={busy} className="inline-flex items-center gap-1 rounded-full bg-red-600 px-4 py-2 text-sm text-white hover:bg-red-500" onClick={async () => {
            setBusy(true)
            await library.remove(doc.id)
            setBusy(false)
          }}>
            {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}确认删除
          </button>
        </div>
      </div>
    </Modal>
  )
}

export function SearchField({ value, onChange, label }) {
  return (
    <div className="flex items-center gap-2 rounded-xl border border-[#383838] bg-[#262626] px-3 py-2.5 focus-within:border-[#757575]">
      <Search className="h-4 w-4 shrink-0 text-[#9B9B9B]" />
      <input
        aria-label={label} placeholder={label} maxLength={120} type="text"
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
  if (!term) return text
  const escaped = term.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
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
