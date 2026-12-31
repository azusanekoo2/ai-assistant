import { Fragment, lazy, Suspense, useCallback, useEffect, useState } from 'react'
import { ArrowLeft, Bookmark, BookOpen, Check, Columns2, Files, FileSearch, FileText, Folders, Loader2, TextSearch, Upload, X } from 'lucide-react'
import useDuplicateReview from '../useDuplicateReview'
import useLibrarySearch from '../useLibrarySearch'
import { UploadItem } from './DocumentSection'
import { fileMeta, Highlight, iconButton, Modal, primary, SearchField, UploadButton } from './LibraryControls'
import DocumentGroups from './DocumentGroups'
import DocumentReader from './DocumentReader'
import PassageSearch from './PassageSearch'
import { PassagePicker, PickedBar } from './PassagePicker'

const ImportReview = lazy(() => import('./ImportReview'))
const Bookmarks = lazy(() => import('./Bookmarks'))
const DocumentComparison = lazy(() => import('./DocumentComparison'))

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
        {doc.group && (
          <span className="mt-1 block truncate text-xs text-[#ABABAB]">
            {new Date(doc.created_at).toLocaleDateString('zh-CN')}{doc.index_mode !== 'keyword' && ` · ${doc.embedding_model || '旧版向量'}`}
          </span>
        )}
        {term && doc.excerpt && (
          <span className="mt-1.5 line-clamp-2 break-all text-xs leading-relaxed text-[#B4B4B4]">
            <Highlight text={doc.excerpt} term={term} />
          </span>
        )}
      </button>
    </div>
  )
}

export default function Library(props) {
  return <PassagePicker {...props}><LibraryView {...props} /></PassagePicker>
}

function LibraryView({ library, onApply, backendInfo }) {
  const { panel, documents, jobs, queue } = library
  const [search, setSearch] = useState('')
  const [passages, setPassages] = useState(false)
  const [target, setTarget] = useState(panel)
  const [detail, setDetail] = useState(Boolean(panel.id))
  const [selection, setSelection] = useState(() => library.scope.map((d) => d.id))
  const [groupsOpen, setGroupsOpen] = useState(false)
  const [compareIds, setCompareIds] = useState(null)
  const [bookmarksOpen, setBookmarksOpen] = useState(false)
  const [checkingFiles, setCheckingFiles] = useState(false)
  const [bookmarkVersion, refreshBookmarks] = useState(0)
  const [groupName, setGroupName] = useState('')
  const [drag, setDrag] = useState(false)
  useEffect(() => {
    setTarget(panel)
    setDetail(Boolean(panel.id))
  }, [panel])
  const showPassage = useCallback((next, mobile = false) => {
    setTarget(next)
    setDetail(mobile)
  }, [])
  const term = passages ? '' : search.trim()
  const [review, setReview] = useState(false)
  const duplicates = useDuplicateReview(review, documents)
  const normal = useLibrarySearch(term, documents)
  const lookup = review ? duplicates : normal
  const limit = backendInfo.maxSelected || 10
  const chosen = selection.map((id) => documents.find((doc) => doc.id === id)).filter(Boolean)
  const missing = chosen.length !== selection.length
  const canApply = !missing && chosen.length > 0 && chosen.length <= limit
  const active = lookup.results.find((d) => d.id === target.id) || lookup.results[0]
  const activeId = passages ? target.id : target.id && !term && !review ? target.id : active?.id
  const anchor = passages ? target.chunk : target.id === activeId && target.chunk ? target.chunk : active?.chunk_index
  const highlights = passages ? target.terms : term
  const pending = jobs.filter((job) => job.state !== 'done')

  const updateSearch = (value) => {
    setPassages(false)
    setReview(false)
    setSearch(value)
    setTarget({})
    if (value.trim() !== term) normal.reset()
  }
  const jumpToBookmark = ({ doc_id, chunk_index }) => {
    updateSearch('')
    setTarget({ id: doc_id, chunk: chunk_index, jump: bookmarkVersion + 1 })
    setDetail(true)
    setBookmarksOpen(false)
    refreshBookmarks((n) => n + 1)
  }
  const applyGroup = (group) => {
    const ids = group.documents.map((doc) => doc.id)
    if (!ids.length || ids.length > limit || ids.some((id) => !documents.some((d) => d.id === id))) return false
    setSelection(ids)
    setGroupName(group.name)
    updateSearch('')
    setTarget({ id: ids[0] })
    setDetail(false)
    setGroupsOpen(false)
    return true
  }
  const toggle = (doc) => {
    setGroupName('')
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
        <header className="flex shrink-0 items-center justify-between gap-2 border-b border-[#383838] px-3 py-3 max-[359px]:px-2 md:px-6 md:py-4">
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
          <div className="flex items-center gap-2 max-[389px]:gap-0.5">
            {backendInfo.bookmarks && (
              <button type="button" title="我的收藏" aria-label="我的收藏"
                className={`${iconButton} inline-flex items-center gap-1.5 text-sm`} onClick={() => setBookmarksOpen(true)}>
                <Bookmark className="h-4 w-4" /><span className="hidden min-[520px]:inline">收藏</span>
              </button>
            )}
            {backendInfo.documentGroups && !passages && (
              <button type="button" title="资料组" aria-label="资料组"
                className={`${iconButton} items-center gap-1.5 text-sm ${detail ? 'hidden md:inline-flex' : 'inline-flex'}`}
                onClick={() => { setGroupsOpen(true); setGroupName(''); library.refresh() }}>
                <Folders className="h-4 w-4" /><span className="hidden min-[455px]:inline">资料组</span>
              </button>
            )}
            {!passages && (
              <div className={detail ? 'hidden md:flex' : 'flex'}>
                <UploadButton library={library} className="inline-flex items-center gap-1.5 rounded-full whitespace-nowrap border border-[#515151] px-3.5 py-2 text-sm hover:bg-[#383838] max-[359px]:px-2" />
              </div>
            )}
            <button type="button" title="关闭资料库" onClick={library.close} className={iconButton}><X className="h-5 w-5" /></button>
          </div>
        </header>
        <div className="flex min-h-0 flex-1">
          <div className={`min-h-0 w-full flex-col bg-[#1C1C1C] md:w-[33%] md:min-w-[260px] md:max-w-[330px] md:border-r md:border-[#383838] ${detail ? 'hidden md:flex' : 'flex'}`}>
            {passages ? (
              <PassageSearch initialQuery={search} documents={documents} selection={selection}
                target={target} semantic={backendInfo.embeddingConfigured} onOpen={showPassage}
                onBack={() => { showPassage({}); setPassages(false) }} />
            ) : (
              <>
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
                  {backendInfo.importReview && (
                    <button type="button" onClick={() => setCheckingFiles(true)}
                      className="mt-2 inline-flex w-full items-center gap-2 rounded-lg px-1 py-1.5 text-xs text-[#DCDCDC] hover:bg-[#2B2B2B]">
                      <FileSearch className="h-3.5 w-3.5" />导入前检查
                      <span className="ml-auto text-[#AFAFAF]">预览、去重和估算</span>
                    </button>
                  )}
                  <div className="mt-2 flex flex-wrap items-center gap-1 px-1 text-xs text-[#AFAFAF]">
                    <span>{review ? (lookup.busy ? '检查中' : lookup.error ? '重复资料' : `重复资料 · ${lookup.total} 组`) : term ? '搜索结果' : '最近上传'}</span>
                    {!review && backendInfo.passageSearch && documents.length > 0 && (
                      <button type="button"
                        className="ml-auto inline-flex items-center gap-1 rounded-lg px-1 py-1.5 text-[#D4D4D4] hover:bg-white/10"
                        onClick={() => { normal.reset(); setPassages(true); showPassage({}) }}>
                        <TextSearch className="h-3.5 w-3.5" />找相关片段
                      </button>
                    )}
                    {(lookup.busy || library.refreshing) && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                    <button type="button" aria-pressed={review} disabled={!review && documents.length < 2}
                      className="ml-auto inline-flex items-center gap-1 rounded-lg px-1 py-1.5 text-[#D4D4D4] hover:bg-white/10 disabled:opacity-40"
                      onClick={() => {
                        updateSearch('')
                        setReview(!review)
                        setDetail(false)
                        if (!review) library.refresh()
                      }}>
                      <Files className="h-3.5 w-3.5" />{review ? '返回全部' : '查找重复'}
                    </button>
                  </div>
                </div>
                <div className="min-h-0 flex-1 space-y-1 overflow-y-auto px-2.5 pb-3">
                  {review && (
                    <div className="space-y-1 px-2.5 py-1 text-xs leading-relaxed text-[#B4B4B4]">
                      <p>同组资料的原文片段和顺序一致。仅供核对，不会自动合并或删除。</p>
                      {lookup.skipped > 0 && <p className="text-amber-200">有 {lookup.skipped} 份资料片段不完整，已跳过。</p>}
                      {lookup.outdated && <p>资料已有更新。<button type="button" className="underline" onClick={library.refresh}>刷新资料</button></p>}
                    </div>
                  )}
                  {groupName && !missing && (
                    <p role="status" className="truncate px-3 py-1.5 text-xs text-[#B4B4B4]" title={groupName}>已选用「{groupName}」</p>
                  )}
                  {missing && (
                    <p role="status" className="px-3 py-1.5 text-xs leading-relaxed text-amber-200">
                      部分所选资料已失效。
                      <button type="button" className="underline" onClick={() => {
                        setGroupName(''); setSelection(chosen.map((doc) => doc.id))
                      }}>移除失效选择</button>
                    </p>
                  )}
                  {pending.map((job) => <UploadItem key={job.id} job={job} queue={queue} />)}
                  {library.error && <p role="alert" className="p-2 text-xs text-rose-300">{library.error}</p>}
                  {lookup.error && (
                    <div role="alert" className="p-2 text-xs text-rose-300">
                      查找失败，<button type="button" onClick={lookup.reload} className="underline">重试</button>
                    </div>
                  )}
                  {lookup.results.map((doc) => (
                    <Fragment key={doc.id}>
                      {doc.groupSize && (
                        <h3 className="px-3 pt-3 pb-1 text-xs font-medium text-[#D4D4D4]">第 {doc.group} 组 · {doc.groupSize} 份</h3>
                      )}
                      <LibraryRow doc={doc} current={doc.id === activeId} term={term}
                        checked={selection.includes(doc.id)} disabled={chosen.length >= limit && !selection.includes(doc.id)}
                        onToggle={() => toggle(doc)}
                        onOpen={() => { setTarget({ id: doc.id, chunk: doc.chunk_index }); setDetail(true) }}
                      />
                    </Fragment>
                  ))}
                  {!lookup.busy && !lookup.error && !lookup.results.length && (
                    <p className="p-4 text-center text-sm leading-relaxed text-[#AFAFAF]">
                      {review ? '没有找到重复资料' : term ? '未找到相关资料' : '可多选或拖入 TXT、MD 和 PDF 文件，单个文件最大 10 MB。'}
                    </p>
                  )}
                  {lookup.more && <button type="button" disabled={lookup.busy} className="w-full p-2 text-xs text-[#D4D4D4] hover:text-white" onClick={lookup.loadMore}>加载更多</button>}
                </div>
              </>
            )}
          </div>
          <div className={`min-w-0 flex-1 flex-col ${detail ? 'flex' : 'hidden md:flex'}`}>
            {activeId ? (
              <DocumentReader
                key={`${activeId}-${anchor || 0}-${target.jump || 0}-${term}`} id={activeId} anchor={anchor}
                bookmarkVersion={bookmarkVersion} detail={detail} term={highlights} library={library} onApply={onApply} backendInfo={backendInfo}
              />
            ) : (
              <div className="flex flex-1 flex-col items-center justify-center gap-3 p-6 text-center text-sm text-[#AFAFAF]">
                <BookOpen className="h-7 w-7" />
                {passages ? '查找相关片段后，可在这里核对上下文。' : review ? (lookup.busy ? '正在核对原文…' : '可返回全部资料查看与搜索。') : term ? (lookup.busy ? '正在查找资料…' : '换个关键词试试') : '上传资料后，可在这里阅读和查找原文片段。'}
              </div>
            )}
          </div>
        </div>
        <PickedBar>
          <footer className="flex shrink-0 items-center justify-between gap-3 border-t border-[#383838] px-4 py-3 md:px-6 md:py-4">
            <div className="min-w-0 text-xs text-[#B4B4B4]">
              <div className="flex items-center gap-2">
                <span className="font-medium text-[#ECECEC]">已选 {chosen.length} / {limit}</span>
                {selection.length > 0 && <button type="button" onClick={() => { setGroupName(''); setSelection([]) }} className="underline underline-offset-2">清空</button>}
              </div>
              {backendInfo.documentComparison && canApply && chosen.length === 2 && (
                <button type="button" onClick={() => setCompareIds(chosen.map((doc) => doc.id))}
                  className="mt-1 inline-flex items-center gap-1.5 rounded-lg border border-[#555] px-2.5 py-1.5 text-[#ECECEC] hover:bg-white/10">
                  <Columns2 className="h-3.5 w-3.5" />对比资料
                </button>
              )}
              <p className="mt-1">限定时关闭联网和 MCP</p>
            </div>
            <button type="button" className={`${primary} shrink-0`} disabled={library.locked || !canApply} onClick={() => onApply(chosen)}>用所选资料提问</button>
          </footer>
        </PickedBar>
      </div>
      {checkingFiles && (
        <Suspense fallback={null}>
          <ImportReview library={library} backendInfo={backendInfo} onClose={() => setCheckingFiles(false)} />
        </Suspense>
      )}
      {bookmarksOpen && (
        <Suspense fallback={null}>
          <Bookmarks identity={library.identity} selection={selection} missing={missing} onOpen={jumpToBookmark}
            onChange={() => refreshBookmarks((n) => n + 1)} onClose={() => setBookmarksOpen(false)} />
        </Suspense>
      )}
      {compareIds && (
        <Suspense fallback={null}>
          <DocumentComparison ids={compareIds} library={library} onClose={() => setCompareIds(null)} />
        </Suspense>
      )}
      {groupsOpen && (
        <DocumentGroups current={chosen} canSave={canApply} refreshLibrary={library.refresh}
          onSelect={applyGroup} onClose={() => setGroupsOpen(false)} />
      )}
    </Modal>
  )
}
