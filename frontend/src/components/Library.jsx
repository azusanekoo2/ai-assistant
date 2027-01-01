import { lazy, Suspense, useCallback, useEffect, useState } from 'react'
import { ArrowLeft, Bookmark, BookOpen, ClipboardPaste, Columns2, Files, FileSearch, Folders, Loader2, TextSearch, Upload, X } from 'lucide-react'
import useDuplicateReview from '../useDuplicateReview'
import useLibrarySearch from '../useLibrarySearch'
import useSelectedDocuments from '../useSelectedDocuments'
import LibraryFilters from './LibraryFilters'
import LibraryResults from './LibraryResults'
import LibrarySelection from './LibrarySelection'
import { iconButton, Modal, primary, UploadButton } from './LibraryControls'
import DocumentGroups from './DocumentGroups'
import DocumentReader from './DocumentReader'
import PassageSearch from './PassageSearch'
import { PassagePicker, PickedBar } from './PassagePicker'

const ImportReview = lazy(() => import('./ImportReview'))
const Bookmarks = lazy(() => import('./Bookmarks'))
const DocumentComparison = lazy(() => import('./DocumentComparison'))

export default function Library(props) {
  return <PassagePicker {...props}><LibraryView {...props} /></PassagePicker>
}

function LibraryView({ library, onApply, backendInfo }) {
  const { panel, documents, total, catalog } = library
  const [filters, setFilters] = useState({})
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
  const limit = backendInfo.maxSelected || 10
  const duplicates = useDuplicateReview(review, catalog, limit, library.refreshing)
  const normal = useLibrarySearch(term, filters, catalog, bookmarkVersion, !review && !passages)
  const lookup = review ? duplicates : normal
  const check = useSelectedDocuments(selection, catalog)
  const chosen = selection.map((id) => check.available.find((doc) => doc.id === id)).filter(Boolean)
  const missing = check.pending || check.error || chosen.length !== selection.length
  const offerLibrary = backendInfo.libraryChat && total > 0 && !selection.length
  const canApply = !missing && chosen.length > 0 && chosen.length <= limit
  const active = lookup.results.find((d) => d.id === target.id) || lookup.results[0]
  const specific = target.id && !term && !review && !normal.filtered
  const activeId = passages || specific ? target.id : active?.id
  const anchor = passages ? target.chunk : target.id === activeId && target.chunk ? target.chunk : active?.chunk_index
  const highlights = passages ? target.terms : term

  const updateSearch = (value) => {
    setPassages(false)
    setReview(false)
    setSearch(value)
    setTarget({})
    if (value.trim() !== term) normal.reset()
  }
  const applyFilters = (next) => {
    setFilters(next)
    updateSearch(search)
    normal.reset()
    setDetail(false)
  }
  const clearSearch = () => {
    updateSearch('')
    setFilters({})
    normal.reset()
  }
  const jumpToBookmark = ({ doc_id, chunk_index }) => {
    clearSearch()
    setTarget({ id: doc_id, chunk: chunk_index, jump: bookmarkVersion + 1 })
    setDetail(true)
    setBookmarksOpen(false)
    refreshBookmarks((n) => n + 1)
  }
  const applyGroup = (group) => {
    const ids = group.documents.map((doc) => doc.id)
    if (!ids.length || ids.length > limit) return false
    if (!catalog.paged && ids.some((id) => !documents.some((d) => d.id === id))) return false
    setSelection(ids)
    setGroupName(group.name)
    clearSearch()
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
    clearSearch()
    library.addFiles(Array.from(event.dataTransfer.files))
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
            <span className="text-xs whitespace-nowrap text-[#B4B4B4] max-[389px]:hidden">{total} 份</span>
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
              <PassageSearch initialQuery={search} documents={check.available} selection={selection}
                target={target} semantic={backendInfo.embeddingConfigured} onOpen={showPassage}
                onBack={() => { showPassage({}); setPassages(false) }} />
            ) : (
              <>
                <div className="shrink-0 p-3.5 pb-2">
                  <LibraryFilters formats={library.formats} value={search} onChange={updateSearch} enabled={catalog.paged && !review}
                    filters={filters} apply={applyFilters} />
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
                    <div className="mt-2 flex flex-wrap gap-2 text-xs text-[#DCDCDC]">
                      <button type="button" onClick={() => setCheckingFiles('files')} title="预览、去重和估算"
                        className="inline-flex items-center gap-2 rounded-lg px-1 py-2 hover:bg-[#2B2B2B]">
                        <FileSearch className="h-3.5 w-3.5" />导入前检查
                      </button>
                      <button type="button" onClick={() => setCheckingFiles('text')}
                        className="ml-auto inline-flex items-center gap-2 rounded-lg px-1 py-2 hover:bg-[#2B2B2B]">
                        <ClipboardPaste className="h-3.5 w-3.5" />粘贴文字
                      </button>
                    </div>
                  )}
                  <div className="mt-2 flex flex-wrap items-center gap-1 px-1 text-xs text-[#AFAFAF]">
                    <span>{review ? (lookup.busy ? '检查中' : lookup.error ? '重复资料' : `重复资料 · ${lookup.total} 组`) : term ? '搜索结果' : normal.filtered ? '筛选结果' : '最近上传'}</span>
                    {!review && backendInfo.passageSearch && total > 0 && (
                      <button type="button"
                        className="ml-auto inline-flex items-center gap-1 rounded-lg px-1 py-1.5 text-[#D4D4D4] hover:bg-white/10"
                        onClick={() => { normal.reset(); setPassages(true); showPassage({}) }}>
                        <TextSearch className="h-3.5 w-3.5" />找相关片段
                      </button>
                    )}
                    {(lookup.busy || library.refreshing) && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                    <button type="button" aria-pressed={review} disabled={!review && total < 2}
                      className="ml-auto inline-flex items-center gap-1 rounded-lg px-1 py-1.5 text-[#D4D4D4] hover:bg-white/10 disabled:opacity-40"
                      onClick={() => {
                        clearSearch()
                        setReview(!review)
                        setDetail(false)
                        if (!review) library.refresh()
                      }}>
                      <Files className="h-3.5 w-3.5" />{review ? '返回全部' : '查找重复'}
                    </button>
                  </div>
                </div>
                <LibraryResults library={library} lookup={lookup} review={review} term={term} activeId={activeId}
                  selection={selection} limit={limit} groupName={groupName} missing={missing} verification={check}
                  onToggle={toggle} onDiscard={() => { setGroupName(''); setSelection(chosen.map((doc) => doc.id)) }}
                  onOpen={(doc) => { setTarget({ id: doc.id, chunk: doc.chunk_index }); setDetail(true) }}
                  onOpenReused={(id) => { clearSearch(); setTarget({ id }); setDetail(true) }}
                  onNavigate={() => { setTarget({}); setDetail(false) }} />
              </>
            )}
          </div>
          <div className={`min-w-0 flex-1 flex-col ${detail ? 'flex' : 'hidden md:flex'}`}>
            {activeId ? (
              <DocumentReader
                key={`${activeId}-${anchor || 0}-${target.jump || 0}-${term}`} id={activeId} anchor={anchor}
                bookmarkVersion={bookmarkVersion} onBookmarkChanged={() => { if (filters.saved) refreshBookmarks((n) => n + 1) }}
                detail={detail} term={highlights} library={library} onApply={onApply} backendInfo={backendInfo}
              />
            ) : (
              <div className="flex flex-1 flex-col items-center justify-center gap-3 p-6 text-center text-sm text-[#AFAFAF]">
                <BookOpen className="h-7 w-7" />
                {passages ? '查找相关片段后，可在这里核对上下文。' : review ? (lookup.busy ? '正在核对原文…' : '可返回全部资料查看与搜索。') : (term || normal.filtered) ? (lookup.busy ? '正在查找资料…' : '换个关键词试试') : '上传资料后，可在这里阅读和查找原文片段。'}
              </div>
            )}
          </div>
        </div>
        <PickedBar>
          <footer className="flex shrink-0 items-center justify-between gap-3 border-t border-[#383838] px-4 py-3 md:px-6 md:py-4">
            <div className="min-w-0 text-xs text-[#B4B4B4]">
              <div className="flex items-center gap-2">
                <LibrarySelection ids={selection} limit={limit} check={check} onRemove={(id) => toggle({ id })}
                  onOpen={(doc) => jumpToBookmark({ doc_id: doc.id })} />
                {selection.length > 0 && <button type="button" onClick={() => { setGroupName(''); setSelection([]) }} className="underline underline-offset-2">清空</button>}
              </div>
              {backendInfo.documentComparison && canApply && chosen.length === 2 && (
                <button type="button" onClick={() => setCompareIds(chosen.map((doc) => doc.id))}
                  className="mt-1 inline-flex items-center gap-1.5 rounded-lg border border-[#555] px-2.5 py-1.5 text-[#ECECEC] hover:bg-white/10">
                  <Columns2 className="h-3.5 w-3.5" />对比资料
                </button>
              )}
              <p className="mt-1">{offerLibrary ? '全部资料含筛选外文件' : '限定时关闭联网和 MCP'}</p>
            </div>
            {offerLibrary ? (
              <button type="button" className={`${primary} shrink-0`} disabled={library.locked} onClick={() => onApply([], true)}>
                仅查全部资料
              </button>
            ) : (
              <button type="button" className={`${primary} shrink-0`} disabled={library.locked || !canApply}
                onClick={() => onApply(chosen)}>用所选资料提问</button>
            )}
          </footer>
        </PickedBar>
      </div>
      {checkingFiles && (
        <Suspense fallback={null}>
          <ImportReview library={library} textMode={checkingFiles === 'text'} backendInfo={backendInfo} onClose={() => setCheckingFiles(false)} />
        </Suspense>
      )}
      {bookmarksOpen && (
        <Suspense fallback={null}>
          <Bookmarks canExport={backendInfo.bookmarkExport} identity={library.identity} selection={selection} missing={missing} onOpen={jumpToBookmark}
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
