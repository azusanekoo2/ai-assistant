import { pdfPages } from '../pdfPages'
import PdfPageJump from './PdfPageJump'
import { useEffect, useRef, useState } from 'react'
import { Bookmark, Check, FileText, Loader2, MessageSquare, MessagesSquare, Pencil, Trash2, X } from 'lucide-react'
import { focusScope } from '../documentScope'
import BookmarkEditor from './BookmarkEditor'
import { PickPassage } from './PassagePicker'
import ChunkNavigation from './ChunkNavigation'
import CopyButton from './CopyButton'
import RelatedConversations from './RelatedConversations'
import SemanticUpgrade from './SemanticUpgrade'
import { readChunks } from '../api/documents'
import { fileMeta, Highlight, iconButton, SearchField } from './LibraryControls'

const PAGE_SIZE = 6
const pageOf = (index) => Math.floor((index - 1) / PAGE_SIZE) + 1

function Filename({ doc, library, related, onRelated }) {
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState('')
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)

  const save = async (event) => {
    event.preventDefault()
    if (!draft.trim() || saving) return
    setSaving(true)
    try {
      await library.rename(doc.id, draft)
      setEditing(false)
    } catch (err) {
      if (err.name !== 'AbortError') setError(err.message)
    } finally {
      setSaving(false)
    }
  }
  if (!editing) {
    return (
      <div className="flex min-w-0 items-center gap-1">
        <h3 className="min-w-0 flex-1 truncate text-[15px] font-semibold" title={doc.filename}>{doc.filename}</h3>
        <button type="button" title="相关会话" aria-pressed={related} onClick={onRelated}
          className={`${iconButton} ${related ? 'bg-white/10 text-white' : ''}`}>
          <MessagesSquare className="h-4 w-4" />
        </button>
        <button type="button" title="重命名文档" className={iconButton} onClick={() => { setEditing(true); setDraft(doc.filename); setError('') }}>
          <Pencil className="h-4 w-4" />
        </button>
        <button type="button" title="删除这份文档" className={`${iconButton} hover:text-rose-300`} onClick={() => library.confirmRemoval(doc)}>
          <Trash2 className="h-4 w-4" />
        </button>
      </div>
    )
  }
  return (
    <form onSubmit={save} onKeyDown={(e) => {
      if (e.key === 'Escape') { e.preventDefault(); setEditing(false) }
    }}>
      <div className="flex min-w-0 items-center gap-1">
        <input autoFocus aria-label="文件名" type="text" maxLength={180} value={draft}
          onChange={(e) => setDraft(e.target.value)} onFocus={(e) => e.target.setSelectionRange(0, Math.max(0, draft.lastIndexOf('.')))}
          className="min-w-0 flex-1 rounded-lg border border-[#757575] bg-[#2F2F2F] px-2.5 py-1.5 text-sm" />
        <button type="submit" className={iconButton} disabled={!draft.trim() || saving} title="保存文件名">
          {saving ? <Loader2 className="h-4 w-4 animate-spin" /> : <Check className="h-4 w-4" />}
        </button>
        <button type="button" className={iconButton} disabled={saving} title="取消重命名" onClick={() => setEditing(false)}><X className="h-4 w-4" /></button>
      </div>
      {error && <p role="alert" className="mt-1 text-xs text-rose-300">{error}</p>}
    </form>
  )
}

function BookmarkButton({ index, saved, onClick }) {
  const label = !saved ? `收藏片段 ${index}` : `编辑片段 ${index} 的收藏${saved.has_note ? '（有备注）' : ''}`
  return (
    <button type="button" title={label} aria-label={label} onClick={onClick}
      className={`inline-flex items-center gap-1 rounded-md px-1 py-1 hover:bg-white/10 ${saved ? 'text-amber-200' : 'text-[#C9C9C9]'}`}>
      <Bookmark className="h-4 w-4" fill={saved ? 'currentColor' : 'none'} />
      {saved?.has_note && <span className="hidden sm:inline">备注</span>}
    </button>
  )
}

export default function DocumentReader({
  id, anchor, term, library, onApply, backendInfo, detail, readOnly = false, bookmarkVersion, onBookmarkChanged,
}) {
  const [related, setRelated] = useState(false)
  const [editing, setEditing] = useState(null)
  const [query, setQuery] = useState('')
  const [focus, setFocus] = useState(anchor)
  const [page, setPage] = useState(anchor ? pageOf(anchor) : 1)
  const [result, setResult] = useState(null)
  const [busy, setBusy] = useState(true)
  const [error, setError] = useState(null)
  const [retry, setRetry] = useState(0)
  const scroll = useRef(null)
  const target = useRef(null)
  const local = library.documents.find((d) => d.id === id)
  const doc = readOnly ? result?.document : local || result?.document
  const plan = result?.semantic_rebuild || result?.semantic_upgrade
  const pages = Math.max(1, Math.ceil((result?.total || 0) / PAGE_SIZE))
  const clean = query.trim()

  useEffect(() => {
    const controller = new AbortController()
    setBusy(true)
    setError(null)
    const timer = setTimeout(async () => {
      try {
        const next = await readChunks(id, page, PAGE_SIZE, clean, controller.signal)
        if (!controller.signal.aborted) setResult(next)
      } catch (err) {
        if (!controller.signal.aborted) setError(err)
      } finally {
        if (!controller.signal.aborted) setBusy(false)
      }
    }, clean ? 180 : 0)
    return () => {
      controller.abort()
      clearTimeout(timer)
    }
    // 同名模型切换版本后，索引模式和模型名都可能不变。以本次文档快照为准。
  }, [id, clean, page, retry, local, library.documents, bookmarkVersion])

  useEffect(() => {
    if (!scroll.current?.clientHeight || busy) return
    // scrollIntoView 会同时滚动外层 dialog，窄屏下返回按钮会消失。
    const container = scroll.current
    const match = (target.current || container).querySelector('mark')
    const destination = match || target.current
    if (!destination) {
      container.scrollTop = 0
      return
    }
    const { top, height } = destination.getBoundingClientRect()
    const offset = match ? (container.clientHeight - height) / 2 : 0
    container.scrollTop += top - container.getBoundingClientRect().top - offset
  }, [result?.chunks, busy, focus, detail])

  const updateBookmark = (marker, missing) => {
    onBookmarkChanged?.()
    if (missing) {
      setRetry((n) => n + 1)
      library.refresh()
      return
    }
    setResult((prev) => {
      if (!prev) return prev
      const bookmarks = (prev.bookmarks || []).filter((row) => row.chunk_index !== editing)
      if (marker) bookmarks.push(marker)
      return { ...prev, bookmarks }
    })
  }

  if (error) {
    return (
      <div role="alert" className="flex flex-1 flex-col items-center justify-center gap-3 p-6 text-center text-sm text-[#B4B4B4]">
        <FileText className="h-7 w-7" />
        {error.status === 404 ? '原文档已删除或不可用，历史引用仍可查看。' : '无法加载文档，请检查网络。'}
        {error.status !== 404 && <button type="button" className="underline" onClick={() => setRetry((r) => r + 1)}>重试</button>}
      </div>
    )
  }

  const navigate = (value) => { setPage(value); setFocus(null) }
  const showContext = (index) => {
    if (index === focus && target.current && !clean) {
      const container = scroll.current
      container.scrollTop += target.current.getBoundingClientRect().top - container.getBoundingClientRect().top
    }
    setFocus(index)
    setQuery('')
    setPage(pageOf(index))
  }
  return (
    <div className="flex min-h-0 flex-1 flex-col" aria-label="文档预览">
      {doc && (
        <div className="shrink-0 px-4 pt-3 pb-2 md:px-6 md:pt-4">
          {readOnly ? (
            <h3 className="truncate text-[15px] font-semibold" title={doc.filename}>{doc.filename}</h3>
          ) : (
            <Filename doc={doc} library={library} related={related} onRelated={() => setRelated((v) => !v)} />
          )}
          <div className="mt-1 flex flex-wrap items-center justify-between gap-2 text-xs text-[#B4B4B4]">
            <span>{fileMeta(doc)} · {new Date(doc.created_at).toLocaleDateString('zh-CN')}</span>
            {!related && <PdfPageJump doc={result?.document} onJump={showContext} />}
            {!readOnly && <button type="button" disabled={library.locked || busy} className="flex items-center gap-1.5 rounded-full bg-[#363636] px-3 py-1.5 text-[#ECECEC] hover:bg-[#424242] disabled:opacity-50" onClick={() => onApply([doc])}>
              <MessageSquare className="h-3.5 w-3.5" />仅问这份
            </button>}
          </div>
          {!readOnly && !related && result && result.document.index_mode !== 'keyword' && (!result.document.index_compatible || !backendInfo.embeddingConfigured) && (
            <p className="mt-2 text-xs leading-relaxed text-amber-200">
              {!result.document.index_compatible ? '向量来源不兼容或无法确认，当前使用关键词检索。' : '未配置向量服务，当前使用关键词检索。'}
            </p>
          )}
          {!readOnly && !related && !error && !busy && plan && (
            <SemanticUpgrade key={plan.plan_id} doc={doc} plan={plan} library={library}
              refresh={() => setRetry((n) => n + 1)} />
          )}
          <div className={related ? 'hidden' : 'mt-3'}>
            <SearchField value={query} onChange={(value) => { setQuery(value); navigate(1) }} label="在这份文档中查找" />
          </div>
        </div>
      )}
      {related && <RelatedConversations id={id} onOpen={library.openConversation} onBack={() => setRelated(false)} />}
      <div ref={scroll} hidden={related} className="min-h-0 flex-1 overflow-y-auto px-4 py-2 md:px-6" aria-busy={busy}>
        {busy ? <Loader2 role="status" aria-label="加载片段" className="mx-auto mt-7 h-5 w-5 animate-spin text-[#B4B4B4]" /> : (
          <>
            {!result?.total && <p className="py-8 text-center text-sm text-[#AFAFAF]">没有匹配的片段</p>}
            {result?.chunks.map((chunk) => (
              <article
                key={chunk.chunk_index} ref={chunk.chunk_index === focus ? target : undefined}
                className={`mb-2.5 rounded-2xl border px-4 py-3 ${chunk.chunk_index === focus ? 'border-[#787878] bg-[#303030]' : 'border-[#383838] bg-[#272727]'}`}
              >
                <div className="mb-2 flex flex-wrap items-center justify-between gap-1 text-xs text-[#B4B4B4]">
                  <span>片段 {chunk.chunk_index}</span>
                  {chunk.pdf_pages && <span className="min-w-0 break-all">{pdfPages(chunk.pdf_pages)}</span>}
                  <div className="ml-auto flex flex-wrap items-center justify-end gap-1.5">
                    {clean && <button type="button" className="text-[#DCDCDC] hover:underline" onClick={() => showContext(chunk.chunk_index)}>查看上下文</button>}
                    {!readOnly && backendInfo.focusLimit && (
                      <button type="button" disabled={library.locked} aria-label={`询问片段 ${chunk.chunk_index}`}
                        className="rounded-full px-1.5 py-1 text-[#DCDCDC] hover:bg-white/10 disabled:opacity-50"
                        onClick={() => onApply(focusScope([doc], { mode: 'chunk', chunk_index: chunk.chunk_index }))}>
                        问这段
                      </button>
                    )}
                    {!readOnly && <PickPassage item={{ doc_id: id, filename: doc.filename, chunk_index: chunk.chunk_index }} />}
                    {!readOnly && backendInfo.bookmarks && (
                      <BookmarkButton index={chunk.chunk_index} saved={result.bookmarks?.find((b) => b.chunk_index === chunk.chunk_index)}
                        onClick={() => setEditing(chunk.chunk_index)} />
                    )}
                    <CopyButton iconOnly label="复制片段" title={`复制片段 ${chunk.chunk_index}`} text={chunk.content} />
                  </div>
                </div>
                <p className="text-[15px] leading-[1.75] whitespace-pre-wrap break-words text-[#ECECEC]">
                  <Highlight text={chunk.content} term={clean || term} />
                </p>
              </article>
            ))}
          </>
        )}
      </div>
      {editing && (
        <BookmarkEditor identity={library.identity} docId={id} index={editing} onClose={() => setEditing(null)} onChange={updateBookmark} />
      )}
      {!related && result && (
        <ChunkNavigation key={clean} page={page} pages={pages} busy={busy} total={result.total}
          clean={clean} navigate={navigate} jump={showContext} />
      )}
    </div>
  )
}
