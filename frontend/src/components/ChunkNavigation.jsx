import { useRef, useState } from 'react'
import { ArrowRight, ChevronLeft, ChevronRight, CornerDownRight, X } from 'lucide-react'
import { iconButton } from './LibraryControls'

export default function ChunkNavigation({ page, pages, busy, total, clean, navigate, jump }) {
  const [number, setNumber] = useState(null)
  const opener = useRef(null)
  const close = () => {
    setNumber(null)
    requestAnimationFrame(() => opener.current?.focus({ preventScroll: true }))
  }
  const index = Number(number)
  const invalid = !Number.isSafeInteger(index) || index < 1 || index > total
  const classes = 'flex shrink-0 items-center justify-between gap-2 px-4 py-2 text-xs text-[#B4B4B4] md:px-6'

  if (number !== null && !clean) {
    return (
      <form className={classes} onSubmit={(event) => {
        event.preventDefault()
        if (!busy && !invalid) { jump(index); close() }
      }} onKeyDown={(event) => {
        if (event.key === 'Escape') { event.preventDefault(); close() }
      }}>
        <label className="flex min-w-0 items-center gap-2">
          <span className="shrink-0">跳至片段</span>
          <input
            type="text" inputMode="numeric" maxLength={String(total).length} autoFocus value={number}
            className="w-20 min-w-0 rounded-lg border border-[#606060] bg-[#2B2B2B] px-2 py-1.5 text-sm text-white tabular-nums"
            onChange={(e) => setNumber(e.target.value.replace(/\D/g, ''))}
            aria-label="片段编号" aria-invalid={Boolean(number) && invalid} placeholder={`1–${total}`}
          />
          <span aria-live="polite" className={`shrink-0 ${number && invalid ? 'text-rose-300' : ''}`}>/ {total}</span>
        </label>
        <div className="flex items-center gap-1">
          <button type="submit" title="前往片段" className={iconButton} disabled={invalid || busy}><ArrowRight className="h-4 w-4" /></button>
          <button type="button" title="取消跳转" className={iconButton} onClick={close}><X className="h-4 w-4" /></button>
        </div>
      </form>
    )
  }

  return (
    <div className={classes}>
      {clean ? <span className="truncate">匹配 {total} 个片段</span> : total > 1 ? (
        <button ref={opener} type="button" disabled={busy} onClick={() => setNumber('')}
          className="inline-flex shrink-0 items-center gap-1.5 rounded-lg py-2 hover:text-white">
          <CornerDownRight className="h-3.5 w-3.5" />跳至片段
        </button>
      ) : <span>共 {total} 个片段</span>}
      {!clean && total > 1 && <span className="hidden min-w-0 truncate lg:block">相邻片段可能包含重复文字</span>}
      {pages > 1 && (
        <div className="flex shrink-0 items-center gap-0.5 md:gap-1.5">
          <button type="button" title="上一页" disabled={busy || page <= 1} onClick={() => navigate(page - 1)} className={iconButton}><ChevronLeft className="h-4 w-4" /></button>
          <span className="tabular-nums" aria-live="polite">第 {page} / {pages} 页</span>
          <button type="button" title="下一页" disabled={busy || page >= pages} onClick={() => navigate(page + 1)} className={iconButton}><ChevronRight className="h-4 w-4" /></button>
        </div>
      )}
    </div>
  )
}
