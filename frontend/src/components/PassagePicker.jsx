import { pdfSuffix } from '../pdfPages'
import { createContext, useContext, useEffect, useRef, useState } from 'react'
import { ArrowRight, Check, Loader2, Plus, X } from 'lucide-react'
import { previewPassages } from '../api/documents'
import { canAdd, positionsFromScope, samePosition, togglePosition } from '../passageSelection'
import { iconButton, Modal, primary } from './LibraryControls'

const Picker = createContext(null)

/** 在资料库的阅读器、查找结果与收藏之间共享一次选段。关闭资料库即舍弃未应用的更改。 */
export function PassagePicker({ children, library, backendInfo, onApply }) {
  const maxDocs = backendInfo.maxSelected
  const limit = backendInfo.focusLimit
  const [positions, set] = useState(() => positionsFromScope(library.scope))
  const [reviewing, review] = useState(Boolean(library.panel.reviewPassages))
  const toggle = (item) => set((prev) => togglePosition(prev, item, maxDocs, limit))
  const enabled = Boolean(backendInfo.passageFocus && maxDocs && limit)
  const picker = enabled ? { positions, maxDocs, limit, toggle, set, review } : null
  return (
    <Picker.Provider value={picker}>
      {children}
      {enabled && reviewing && positions.length > 0 && (
        <Review library={library} onApply={onApply} />
      )}
    </Picker.Provider>
  )
}

export function PickPassage({ item, compact = false }) {
  const picker = useContext(Picker)
  if (!picker) return null
  const { positions, maxDocs, limit, toggle } = picker
  const picked = positions.some((other) => samePosition(other, item))
  const disabled = !picked && !canAdd(positions, item, maxDocs, limit)
  const hint = disabled ? `最多 ${maxDocs} 份资料、${limit} 段` : picked ? '移出选段' : '加入选段'
  const Icon = picked ? Check : Plus
  return (
    <button type="button" aria-label={`选取 ${item.filename} 片段 ${item.chunk_index}`}
      aria-pressed={picked} disabled={disabled} title={hint} onClick={() => toggle(item)}
      className={`inline-flex shrink-0 items-center gap-1 rounded-full text-xs disabled:cursor-not-allowed disabled:opacity-40 ${
        compact ? 'p-2' : 'px-2 py-1.5'
      } ${picked ? 'bg-[#D4D4D4] text-[#171717]' : 'text-[#D4D4D4] hover:bg-white/10'}`}>
      <Icon className="h-3.5 w-3.5" />{!compact && (picked ? '已选' : '选段')}
    </button>
  )
}

export function PickedBar({ children = null }) {
  const picker = useContext(Picker)
  if (!picker?.positions.length) return children
  const { positions, maxDocs, limit, set, review } = picker
  const docs = new Set(positions.map((p) => p.doc_id)).size
  return (
    <div role="region" aria-label="已选原文" className="flex shrink-0 flex-wrap items-center gap-2 border-t border-[#414141] bg-[#292929] px-4 py-2 text-xs md:px-6">
      <span aria-live="polite" className="mr-auto tabular-nums text-[#ECECEC]">
        {positions.length} / {limit} 段 · {docs} 份资料{docs >= maxDocs && '（已达文件上限）'}
        {children && <span className="mt-1 hidden text-[#B4B4B4] sm:block">清空选段后可按整份资料提问</span>}
      </span>
      <button type="button" className="py-1.5 text-[#B4B4B4] hover:text-white" onClick={() => set([])}>清空选段</button>
      <button type="button" onClick={() => review(true)}
        className="inline-flex items-center gap-1 rounded-full border border-[#777] px-2.5 py-1.5 font-medium text-white hover:bg-[#404040]">
        核对选段<ArrowRight className="h-3.5 w-3.5" />
      </button>
    </div>
  )
}

function Review({ library, onApply }) {
  const { positions, review, toggle } = useContext(Picker)
  const [attempt, retry] = useState(0)
  const [result, update] = useState(null)
  const scroll = useRef(null)
  const current = result?.positions === positions && result.attempt === attempt ? result : null
  const { data, error } = current || {}
  const { identity } = library
  const close = () => review(false)
  useEffect(() => {
    const controller = new AbortController()
    const signal = AbortSignal.any([controller.signal, identity])
    previewPassages(positions, signal).then((data) => {
      if (signal.aborted) return
      update({ positions, attempt, data })
      if (scroll.current) scroll.current.scrollTop = 0
    }).catch((error) => {
      if (!signal.aborted) update({ positions, attempt, error })
    })
    return () => controller.abort()
  }, [positions, attempt, identity])

  const remove = (item) => {
    toggle(item)
    if (positions.length === 1) close()
  }
  return (
    <Modal titleId="review-excerpts" onClose={close}
      className="h-[84dvh] max-h-[94dvh] w-[640px] max-w-[94vw] rounded-3xl max-md:h-[94dvh] max-md:rounded-2xl">
      <div className="flex h-full flex-col">
        <header className="shrink-0 space-y-2 border-b border-[#383838] px-4 py-3 md:px-6 md:py-4">
          <div className="flex items-center justify-between">
            <h2 id="review-excerpts" className="text-[22px] font-semibold">核对选段</h2>
            <button type="button" className={iconButton} title="关闭选段预览" onClick={close}><X className="h-5 w-5" /></button>
          </div>
          <p className="text-xs leading-relaxed text-[#C5C5C5]">
            这里只核对原文。发送问题时，对话模型会收到所选原文、文件名和同范围对话，可能收费。不附私人备注，不联网检索。
          </p>
        </header>
        <section ref={scroll} aria-label="选段内容" aria-busy={!current} className="min-h-0 flex-1 overflow-y-auto px-4 md:px-6">
          {!current && <Loader2 role="status" aria-label="正在核对选段" className="mx-auto mt-12 h-5 w-5 animate-spin" />}
          {error && (
            <div role="alert" className="mt-4 rounded-xl bg-amber-500/10 px-3 py-3 text-sm text-amber-200">
              {error.status === 404 ? '所选资料或片段已失效。请移出失效的选段，或返回资料库重新选择。' : '未能核对全部选段。'}
              <button type="button" className="ml-2 underline" onClick={() => retry((n) => n + 1)}>重新核对</button>
            </div>
          )}
          {(data?.sources || (error ? positions : [])).map((item, i) => (
            <article key={`${item.doc_id}-${item.chunk_index}`} className="border-b border-[#393939] py-4 last:border-none">
              <div className="flex items-start justify-between gap-3 text-xs text-[#B4B4B4]">
                <div className="min-w-0 space-y-1">
                  <div>{data && `选段 ${i + 1} · `}片段 {item.chunk_index}{pdfSuffix(item)}</div>
                  <h3 className="text-sm font-medium text-[#ECECEC] [overflow-wrap:anywhere]">{item.filename}</h3>
                </div>
                <button type="button" onClick={() => remove(item)} className={iconButton}
                  aria-label={`移出 ${item.filename} 片段 ${item.chunk_index}`} title="移出选段"><X className="h-4 w-4" /></button>
              </div>
              {data && <p className="mt-2 text-sm leading-6 whitespace-pre-wrap text-[#D4D4D4] [overflow-wrap:anywhere]">{item.content}</p>}
            </article>
          ))}
        </section>
        <footer className="flex shrink-0 items-center justify-between gap-3 border-t border-[#383838] px-4 py-3 md:px-6">
          <button type="button" onClick={close} className="py-1.5 text-sm text-[#CFCFCF] hover:text-white">继续选段</button>
          <button type="button" disabled={!data || library.locked} onClick={() => onApply(data.document_scope)}
            className={primary}>带回输入框 · {positions.length} 段</button>
        </footer>
      </div>
    </Modal>
  )
}
