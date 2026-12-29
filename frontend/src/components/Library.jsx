import { useEffect, useState } from 'react'
import { ArrowLeft, BookOpen, Check, FileText, Loader2, Upload, X } from 'lucide-react'
import { searchDocuments } from '../api/documents'
import { UploadItem } from './DocumentSection'
import { fileMeta, Highlight, iconButton, Modal, primary, SearchField, UploadButton } from './LibraryControls'
import DocumentReader from './DocumentReader'

function useSearch(term, documents) {
  const [results, setResults] = useState([])
  const [cursor, setCursor] = useState(null)
  const offset = cursor?.docs === documents ? cursor.offset : 0
  const [more, setMore] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)

  useEffect(() => {
    if (!term) {
      setBusy(false)
      setError('')
      return
    }
    const controller = new AbortController()
    setBusy(true)
    setError('')
    const timer = setTimeout(async () => {
      try {
        const data = await searchDocuments(term, offset, controller.signal)
        if (controller.signal.aborted) return
        setResults((prev) => offset ? [...prev, ...data.documents] : data.documents)
        setMore(data.has_more)
      } catch (err) {
        if (!controller.signal.aborted) setError(err.message)
      } finally {
        if (!controller.signal.aborted) setBusy(false)
      }
    }, offset ? 0 : 220)
    return () => {
      clearTimeout(timer)
      controller.abort()
    }
  }, [term, offset, documents, retry])

  return {
    results: term ? results : documents, busy, error, more: Boolean(term) && more,
    loadMore: () => setCursor({ docs: documents, offset: results.length }),
    reset: () => { setCursor(null); setResults([]); setMore(false) },
    reload: () => setRetry((n) => n + 1),
  }
}

function LibraryRow({ doc, current, term, checked, disabled, onToggle, onOpen }) {
  return (
    <div className={`flex items-start gap-2.5 rounded-xl px-3 transition-colors ${current ? 'bg-[#343434]' : 'hover:bg-[#2A2A2A]'}`}>
      <label className={`relative mt-3.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-[5px] border focus-within:ring-2 focus-within:ring-[#B4B4B4] ${checked ? 'border-white bg-white text-[#171717]' : 'border-[#707070]'} ${disabled ? 'opacity-30' : ''}`}>
        <input type="checkbox" aria-label={`选择 ${doc.filename}`} checked={checked} disabled={disabled}
          onChange={onToggle} className="absolute h-7 w-7 cursor-pointer opacity-0 disabled:cursor-not-allowed" />
        {checked && <Check className="pointer-events-none h-3.5 w-3.5" strokeWidth={3} />}
      </label>
      <button type="button" aria-current={current ? 'true' : undefined} title={doc.filename} onClick={onOpen} className="min-w-0 flex-1 py-3 text-left">
        <span className="block truncate text-sm font-medium text-[#ECECEC]"><Highlight text={doc.filename} term={term} /></span>
        <span className="mt-1 flex flex-wrap items-center gap-1 text-xs text-[#ABABAB]">
          <FileText className="h-3 w-3" />{fileMeta(doc)}
        </span>
        {term && doc.excerpt && (
          <span className="mt-1.5 line-clamp-2 break-all text-xs leading-relaxed text-[#B4B4B4]">
            <Highlight text={doc.excerpt} term={term} />
          </span>
        )}
      </button>
    </div>
  )
}

export default function Library({ library, onApply, backendInfo }) {
  const { panel, documents, jobs, queue } = library
  const [search, setSearch] = useState('')
  const [target, setTarget] = useState(panel)
  const [detail, setDetail] = useState(Boolean(panel.id))
  const [selection, setSelection] = useState(() => library.scope.filter((d) => !d.missing).map((d) => d.id))
  const [drag, setDrag] = useState(false)
  useEffect(() => {
    setTarget(panel)
    setDetail(Boolean(panel.id))
  }, [panel])
  const term = search.trim()
  const lookup = useSearch(term, documents)
  const limit = backendInfo.maxSelected || 10
  const chosen = documents.filter((doc) => selection.includes(doc.id))
  const active = lookup.results.find((d) => d.id === target.id) || lookup.results[0]
  const activeId = target.id && !term ? target.id : active?.id
  const anchor = target.id === activeId && target.chunk ? target.chunk : active?.chunk_index
  const pending = jobs.filter((job) => job.state !== 'done')

  const updateSearch = (value) => {
    setSearch(value)
    setTarget({})
    if (value.trim() !== term) lookup.reset()
  }
  const toggle = (doc) => {
    setSelection((prev) => prev.includes(doc.id)
      ? prev.filter((id) => id !== doc.id)
      : [...prev, doc.id])
  }
  const dropFiles = (event) => {
    event.preventDefault()
    setDrag(false)
    setDetail(false)
    updateSearch('')
    queue.add(Array.from(event.dataTransfer.files), library.keywordOnly)
  }

  return (
    <Modal className="h-dvh max-h-dvh w-screen max-w-full md:h-[min(80dvh,760px)] md:max-w-[min(94vw,1020px)] md:rounded-3xl" titleId="library-title" onClose={library.close}>
      <div
        className="relative flex h-full flex-col"
        onDragOver={(e) => {
          e.preventDefault()
          if (e.dataTransfer.types.includes('Files')) setDrag(true)
        }}
        onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget)) setDrag(false) }}
        onDrop={dropFiles}
      >
        {drag && (
          <div className="pointer-events-none absolute inset-3 z-20 flex flex-col items-center justify-center gap-3 rounded-2xl border-2 border-dashed border-[#B4B4B4] bg-[#171717]/95 text-sm">
            <Upload className="h-6 w-6" />{library.keywordOnly ? '松开以按关键词导入' : '松开以上传资料'}
          </div>
        )}
        <header className="flex shrink-0 items-center justify-between gap-2 border-b border-[#383838] px-3 py-3 md:px-6 md:py-4">
          <div className="flex min-w-0 items-center gap-2.5">
            {detail && (
              <button type="button" title="返回列表" className={`${iconButton} md:hidden`} onClick={() => setDetail(false)}>
                <ArrowLeft className="h-4 w-4" />
              </button>
            )}
            <BookOpen className={`h-5 w-5 shrink-0 max-[359px]:hidden ${detail ? 'hidden md:block' : ''}`} />
            <h2 id="library-title" className="text-[22px] font-semibold whitespace-nowrap">资料库</h2>
            <span className="text-xs whitespace-nowrap text-[#B4B4B4] max-[389px]:hidden">{documents.length} 份</span>
          </div>
          <div className="flex items-center gap-2">
            <div className={detail ? 'hidden md:flex' : 'flex'}>
              <UploadButton library={library} className="inline-flex items-center gap-1.5 rounded-full whitespace-nowrap border border-[#515151] px-3.5 py-2 text-sm hover:bg-[#383838]" />
            </div>
            <button type="button" title="关闭资料库" onClick={library.close} className={iconButton}><X className="h-5 w-5" /></button>
          </div>
        </header>
        <div className="flex min-h-0 flex-1">
          <div className={`min-h-0 w-full flex-col bg-[#1C1C1C] md:w-[33%] md:min-w-[260px] md:max-w-[330px] md:border-r md:border-[#383838] ${detail ? 'hidden md:flex' : 'flex'}`}>
            <div className="shrink-0 p-3.5 pb-2">
              <SearchField value={search} onChange={updateSearch} label="搜索文件名或正文" />
              {backendInfo.keywordImport && (
                <div className="mt-3 px-1 text-xs text-[#B4B4B4]">
                  {backendInfo.embeddingConfigured ? (
                    <label className="inline-flex cursor-pointer items-center gap-2 hover:text-[#ECECEC]">
                      <input type="checkbox" className="h-3.5 w-3.5 accent-white"
                        checked={library.keywordOnly} onChange={(e) => library.setPreferKeyword(e.target.checked)} />
                      新文件仅按关键词导入
                    </label>
                  ) : <p>未配置向量服务，可按关键词导入。</p>}
                  {library.keywordOnly && (
                    <p className="mt-1.5 leading-relaxed">导入时不调用向量服务。提问时会将相关片段发给对话模型。</p>
                  )}
                </div>
              )}
              <p className="mt-3 flex items-center justify-between px-1 text-xs text-[#AFAFAF]">
                <span>{term ? '搜索结果' : '最近上传'}</span>
                {(lookup.busy || library.refreshing) && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              </p>
            </div>
            <div className="min-h-0 flex-1 space-y-1 overflow-y-auto px-2.5 pb-3">
              {pending.map((job) => <UploadItem key={job.id} job={job} queue={queue} />)}
              {library.error && <p role="alert" className="p-2 text-xs text-rose-300">{library.error}</p>}
              {lookup.error && (
                <div role="alert" className="p-2 text-xs text-rose-300">
                  查找失败，<button type="button" onClick={lookup.reload} className="underline">重试</button>
                </div>
              )}
              {lookup.results.map((doc) => (
                <LibraryRow key={doc.id} doc={doc} current={doc.id === activeId} term={term}
                  checked={selection.includes(doc.id)} disabled={chosen.length >= limit && !selection.includes(doc.id)}
                  onToggle={() => toggle(doc)}
                  onOpen={() => { setTarget({ id: doc.id, chunk: doc.chunk_index }); setDetail(true) }}
                />
              ))}
              {!lookup.busy && !lookup.error && !lookup.results.length && (
                <p className="p-4 text-center text-sm leading-relaxed text-[#AFAFAF]">
                  {term ? '未找到相关资料' : '可多选或拖入 TXT、MD 和 PDF 文件，单个文件最大 10 MB。'}
                </p>
              )}
              {lookup.more && <button type="button" disabled={lookup.busy} className="w-full p-2 text-xs text-[#D4D4D4] hover:text-white" onClick={lookup.loadMore}>加载更多</button>}
            </div>
          </div>
          <div className={`min-w-0 flex-1 flex-col ${detail ? 'flex' : 'hidden md:flex'}`}>
            {activeId ? (
              <DocumentReader
                key={`${activeId}-${anchor || 0}-${term}`} id={activeId} anchor={anchor}
                detail={detail} term={term} library={library} onApply={onApply} backendInfo={backendInfo}
              />
            ) : (
              <div className="flex flex-1 flex-col items-center justify-center gap-3 p-6 text-center text-sm text-[#AFAFAF]">
                <BookOpen className="h-7 w-7" />
                {term ? (lookup.busy ? '正在查找资料…' : '换个关键词试试') : '上传资料后，可在这里阅读和查找原文片段。'}
              </div>
            )}
          </div>
        </div>
        <footer className="flex shrink-0 items-center justify-between gap-3 border-t border-[#383838] px-4 py-3 md:px-6 md:py-4">
          <div className="min-w-0 text-xs text-[#B4B4B4]">
            <div className="flex items-center gap-2">
              <span className="font-medium text-[#ECECEC]">已选 {chosen.length} / {limit}</span>
              {chosen.length > 0 && <button type="button" onClick={() => setSelection([])} className="underline underline-offset-2">清空</button>}
            </div>
            <p className="mt-1">限定时关闭联网和 MCP</p>
          </div>
          <button type="button" className={`${primary} shrink-0`} disabled={library.locked || !chosen.length} onClick={() => onApply(chosen)}>用所选资料提问</button>
        </footer>
      </div>
    </Modal>
  )
}
