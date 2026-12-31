import { pdfSuffix } from '../pdfPages'
import { useEffect, useRef, useState } from 'react'
import { Bookmark, ChevronLeft, ChevronRight, Download, Loader2, Pencil, RefreshCw, X } from 'lucide-react'
import { BOOKMARK_LIMIT, searchBookmarks } from '../api/bookmarks'
import BookmarkEditor from './BookmarkEditor'
import BookmarkExport from './BookmarkExport'
import { PickPassage, PickedBar } from './PassagePicker'
import { Highlight, iconButton, Modal, SearchField } from './LibraryControls'

function Entry({ item, term, onOpen, onEdit }) {
  const date = new Date(item.updated_at)
  return (
    <article className="space-y-2.5 border-b border-[#393939] py-4 last:border-none">
      <div className="flex items-start justify-between gap-3 text-xs text-[#B4B4B4]">
        <div className="min-w-0">
          <h3 className="mb-1 truncate text-sm font-medium text-[#ECECEC]" title={item.filename}>
            <Highlight text={item.filename} term={term} />
          </h3>
          <span className="break-all">片段 {item.chunk_index}{pdfSuffix(item)} · </span>
          <time dateTime={item.updated_at} title={date.toLocaleString('zh-CN')}>{date.toLocaleDateString('zh-CN')}</time>
        </div>
        <button type="button" title="编辑收藏" aria-label={`编辑 ${item.filename} 片段 ${item.chunk_index} 的收藏`}
          className={`${iconButton} inline-flex items-center gap-1`} onClick={() => onEdit(item)}>
          <Pencil className="h-3.5 w-3.5" />编辑
        </button>
      </div>
      {item.note && (
        <p className="max-h-32 overflow-auto rounded-xl bg-[#303030] px-3 py-2.5 text-sm leading-6 whitespace-pre-wrap [overflow-wrap:anywhere]">
          <Highlight text={item.note} term={term} />
        </p>
      )}
      <blockquote className="max-h-28 overflow-auto border-l-2 border-[#5B5B5B] pl-3 text-sm leading-6 whitespace-pre-wrap text-[#C9C9C9] [overflow-wrap:anywhere]">
        <Highlight text={item.content} term={term} />
      </blockquote>
      <div className="flex items-center justify-between">
        <button type="button" className="py-1 text-xs underline-offset-4 hover:underline"
          onClick={() => onOpen(item)}>查看原文</button>
        <PickPassage item={item} />
      </div>
    </article>
  )
}

const initial = { query: '', onlyNotes: false, selected: false, offset: 0 }

export default function Bookmarks({ canExport, identity, selection, missing, onClose, onChange, onOpen }) {
  const [request, setRequest] = useState(initial)
  const [response, setResponse] = useState(null)
  const [exporting, setExporting] = useState(null)
  const [editing, setEditing] = useState(null)
  const scroll = useRef(null)
  const { selected, onlyNotes, query, offset } = request
  const scope = selected ? selection : undefined
  const blocked = selected && (missing || !selection.length)
  const current = !blocked && response?.request === request && response.scope === scope ? response : null
  const data = current?.data
  const error = current?.error
  const loading = !blocked && !current
  const change = (update) => setRequest({ ...request, offset: 0, ...update })
  const reload = () => change({ offset })

  useEffect(() => {
    if (blocked) return
    const controller = new AbortController()
    const signal = AbortSignal.any([controller.signal, identity])
    const timer = setTimeout(async () => {
      try {
        const data = await searchBookmarks({ ...request, documentIds: scope }, signal)
        if (signal.aborted) return
        if (request.offset > 0 && !data.bookmarks.length) {
          const offset = Math.floor(Math.max(0, data.total - 1) / BOOKMARK_LIMIT) * BOOKMARK_LIMIT
          if (offset < request.offset) {
            setRequest({ ...request, offset })
            return
          }
        }
        setResponse({ request, scope, data })
        if (scroll.current) scroll.current.scrollTop = 0
      } catch (error) {
        if (!signal.aborted) setResponse({ request, scope, error })
      }
    }, request.query.trim() && !request.offset ? 180 : 0)
    return () => {
      clearTimeout(timer)
      controller.abort()
    }
  }, [request, scope, blocked, identity])

  return (
    <Modal titleId="bookmark-list" onClose={onClose}
      className="h-[84dvh] max-h-[94dvh] w-[640px] max-w-[94vw] rounded-3xl max-md:h-[94dvh] max-md:rounded-2xl">
      <div className="flex h-full min-h-0 flex-col">
        <header className="shrink-0 space-y-3 border-b border-[#383838] px-4 py-3 md:px-6 md:py-4">
          <div className="flex items-center gap-2">
            <Bookmark className="h-5 w-5" />
            <h2 id="bookmark-list" className="mr-auto text-[22px] font-semibold">我的收藏</h2>
            {canExport && (
              <button type="button" className={iconButton} title="导出收藏" disabled={!data?.total}
                onClick={() => setExporting({ filter: request, total: data.total, query, onlyNotes, documentIds: scope })}>
                <Download className="h-4 w-4" />
              </button>
            )}
            <button type="button" className={iconButton} title="刷新收藏" disabled={loading} onClick={reload}>
              <RefreshCw className="h-4 w-4" />
            </button>
            <button type="button" className={iconButton} title="关闭收藏" onClick={onClose}><X className="h-5 w-5" /></button>
          </div>
          <SearchField label="搜索备注、文件名或原文" value={query} onChange={(query) => change({ query })} />
          <div className="flex flex-wrap gap-x-4 gap-y-2 text-xs text-[#D4D4D4]">
            <label className="inline-flex cursor-pointer items-center gap-2">
              <input type="checkbox" className="h-4 w-4 accent-white" checked={onlyNotes}
                onChange={(e) => change({ onlyNotes: e.target.checked })} />
              仅看有备注
            </label>
            {(selection.length > 0 || selected) && (
              <label className="inline-flex cursor-pointer items-center gap-2">
                <input type="checkbox" className="h-4 w-4 accent-white" checked={selected}
                  onChange={(e) => change({ selected: e.target.checked })} />
                仅所选 {selection.length} 份资料
              </label>
            )}
          </div>
        </header>
        <section aria-label="收藏片段" aria-busy={loading} ref={scroll} className="min-h-0 flex-1 overflow-y-auto px-4 md:px-6">
          {loading && <Loader2 role="status" aria-label="加载收藏" className="mx-auto mt-10 h-5 w-5 animate-spin" />}
          {(error || blocked) && (
            <div role="alert" className="space-y-2 py-10 text-center text-sm text-amber-200">
              {blocked || error?.status === 404 ? (
                <p>部分所选资料已失效，请返回资料库重新选择。</p>
              ) : (
                <><p>无法加载收藏。</p><button type="button" className="underline" onClick={reload}>重试</button></>
              )}
            </div>
          )}
          {data?.total === 0 && (
            <div className="px-3 py-12 text-center text-sm leading-relaxed text-[#C1C1C1]">
              {onlyNotes || selected || query.trim() ? '没有符合条件的收藏。' : '还没有收藏。打开文档，点片段旁的书签图标即可收藏。'}
            </div>
          )}
          {data?.bookmarks.map((item) => (
            <Entry key={item.id} item={item} term={query.trim()} onOpen={onOpen} onEdit={setEditing} />
          ))}
        </section>
        <PickedBar />
        <footer className="flex shrink-0 items-center justify-between border-t border-[#383838] px-4 py-2 text-xs md:px-6">
          <span aria-live="polite" className="tabular-nums">
            {data && (data.total ? `${data.offset + 1}–${data.offset + data.bookmarks.length} / ${data.total} 条` : '0 条')}
          </span>
          <div className="flex items-center gap-2">
            <button type="button" className={iconButton} disabled={!data?.offset} title="上一页收藏"
              onClick={() => change({ offset: Math.max(0, offset - BOOKMARK_LIMIT) })}><ChevronLeft className="h-4 w-4" /></button>
            <button type="button" className={iconButton} disabled={!data?.has_more} title="下一页收藏"
              onClick={() => change({ offset: offset + BOOKMARK_LIMIT })}><ChevronRight className="h-4 w-4" /></button>
          </div>
        </footer>
      </div>
      {canExport && exporting && exporting.filter === current?.request && exporting.documentIds === scope && (
        <BookmarkExport request={exporting} identity={identity}
          onClose={(refresh) => { setExporting(null); if (refresh) reload() }} />
      )}
      {editing && (
        <BookmarkEditor identity={identity} initial={editing} docId={editing.doc_id} index={editing.chunk_index} onClose={() => setEditing(null)}
          onChange={() => { onChange(); reload() }} />
      )}
    </Modal>
  )
}
