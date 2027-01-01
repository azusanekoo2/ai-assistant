import { pdfSuffix } from '../pdfPages'
import { Fragment, useEffect, useRef } from 'react'
import { Check, ChevronLeft, ChevronRight, FileText } from 'lucide-react'
import { UploadItem } from './DocumentSection'
import { fileMeta, Highlight } from './LibraryControls'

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
          <FileText className="h-3 w-3" />{fileMeta(doc)}{pdfSuffix(doc)}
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

function DuplicateNavigation({ lookup, navigate }) {
  const { number, pageCount, goTo } = lookup
  if (pageCount < 2) return null
  const jump = (n) => {
    if (n !== number) navigate(() => goTo(n))
  }
  return (
    <nav aria-label="重复资料翻页" className="flex shrink-0 items-center justify-between gap-1 border-t border-[#383838] px-2 py-1 text-xs text-[#D4D4D4]">
      <button type="button" aria-label="上一页重复资料" disabled={number === 1} onClick={() => jump(number - 1)}
        className="rounded-lg p-2 hover:bg-white/10 disabled:opacity-40"><ChevronLeft className="h-4 w-4" /></button>
      <form key={number} className="flex items-center gap-1.5 tabular-nums" onSubmit={(event) => {
        event.preventDefault()
        jump(event.currentTarget.elements.page.valueAsNumber)
      }}>
        <label className="flex items-center gap-1.5">第
          <input type="number" name="page" aria-label="重复资料页码" inputMode="numeric" min={1} max={pageCount}
            required defaultValue={number}
            className="w-12 rounded-md border border-[#515151] bg-[#212121] px-1 py-1.5 text-center" />
          / {pageCount} 页
        </label>
        <button type="submit" className="rounded-lg px-2 py-2 hover:bg-white/10">跳转</button>
      </form>
      <button type="button" aria-label="下一页重复资料" disabled={number === pageCount} onClick={() => jump(number + 1)}
        className="rounded-lg p-2 hover:bg-white/10 disabled:opacity-40"><ChevronRight className="h-4 w-4" /></button>
    </nav>
  )
}

export default function LibraryResults({
  library, lookup, review, term, activeId, selection, limit, groupName, missing, verification,
  onToggle, onOpen, onDiscard, onNavigate,
}) {
  const list = useRef(null)
  const { jobs, queue } = library
  const pending = jobs.filter((job) => job.state !== 'done')
  useEffect(() => {
    list.current.scrollTop = 0
  }, [lookup.key, lookup.number, review])
  const navigate = (action) => {
    action()
    onNavigate()
  }
  return (
    <>
      <div ref={list} className="min-h-0 flex-1 space-y-1 overflow-y-auto px-2.5 pb-3">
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
        {verification.pending ? (
          <p role="status" className="px-3 py-2 text-xs text-[#B4B4B4]">正在核对所选资料…</p>
        ) : verification.error ? (
          <p role="alert" className="px-3 py-2 text-xs text-amber-200">
            核对所选资料失败。<button type="button" className="underline" onClick={verification.reload}>重新核对</button>
          </p>
        ) : missing && (
          <p role="status" className="px-3 py-1.5 text-xs leading-relaxed text-amber-200">
            部分所选资料已失效。<button type="button" className="underline" onClick={onDiscard}>移除失效选择</button>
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
              <h3 className="px-3 pt-3 pb-1 text-xs font-medium text-[#D4D4D4]">第 {doc.group} 组 · {doc.groupSize} 份{doc.groupRange}</h3>
            )}
            <LibraryRow doc={doc} current={doc.id === activeId} term={term}
              checked={selection.includes(doc.id)} disabled={selection.length >= limit && !selection.includes(doc.id)}
              onToggle={() => onToggle(doc)}
              onOpen={() => onOpen(doc)}
            />
          </Fragment>
        ))}
        {!lookup.busy && !lookup.error && !lookup.outdated && !lookup.results.length && (
          <p className="p-4 text-center text-sm leading-relaxed text-[#AFAFAF]">
            {review ? '没有找到重复资料' : (term || lookup.filtered || lookup.number > 1) ? '未找到相关资料' : `可多选或拖入 ${library.formats.label} 文件，单个文件最大 10 MB。`}
          </p>
        )}

      </div>
      {review && <DuplicateNavigation lookup={lookup} navigate={navigate} />}
      {!review && (lookup.number > 1 || lookup.more) && (
        <nav aria-label="资料翻页" className="flex shrink-0 items-center justify-between border-t border-[#383838] px-3 py-1 text-xs text-[#D4D4D4]">
          <button type="button" aria-label="上一页资料" disabled={lookup.number < 2} onClick={() => navigate(lookup.previous)}
            className="inline-flex items-center gap-1 rounded-lg p-2 hover:bg-white/10 disabled:opacity-40">
            <ChevronLeft className="h-4 w-4" />上一页
          </button>
          <span aria-live="polite" className="tabular-nums">第 {lookup.number} 页</span>
          <button type="button" aria-label="下一页资料" disabled={!lookup.more} onClick={() => navigate(lookup.next)}
            className="inline-flex items-center gap-1 rounded-lg p-2 hover:bg-white/10 disabled:opacity-40">
            下一页<ChevronRight className="h-4 w-4" />
          </button>
        </nav>
      )}
    </>
  )
}
