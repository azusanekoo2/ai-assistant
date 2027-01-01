import { pdfSuffix } from '../pdfPages'
import { useLayoutEffect, useMemo, useRef, useState } from 'react'
import { ArrowLeft, Loader2, Search } from 'lucide-react'
import { retrievePassages } from '../api/documents'
import { PickPassage } from './PassagePicker'
import { Highlight, SearchField } from './LibraryControls'

const method = { keyword: '关键词', hybrid: '混合排序', semantic: '语义' }
const status = {
  not_requested: '已按关键词查找',
  ready: '已结合语义与关键词查找',
  no_compatible_index: '范围内没有兼容的语义索引，已按关键词查找。',
  not_configured: '未配置向量服务，已按关键词查找。',
  unavailable: '向量服务暂不可用，已按关键词查找。',
}

function hitTarget(hit) {
  return { id: hit.doc_id, chunk: hit.chunk_index, terms: hit.matched_terms }
}

function preview(hit) {
  const text = hit.content
  const lower = text.toLowerCase()
  const at = hit.matched_terms.map((term) => lower.indexOf(term)).filter((i) => i >= 0)
  const start = at.length ? Math.max(0, Math.min(...at) - 32) : 0
  return (start ? '…' : '') + text.slice(start, start + 180) + (text.length > start + 180 ? '…' : '')
}

export default function PassageSearch({
  initialQuery, documents, selection, target, semantic, onBack, onOpen,
}) {
  const [query, setQuery] = useState(initialQuery)
  const [result, setResult] = useState(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState('')
  const active = useRef(null)
  const byId = useMemo(() => new Map(documents.map((d) => [d.id, d])), [documents])
  const missing = selection.some((id) => !byId.has(id))
  // 仅用于失效旧结果。范围改变时不自动重复请求，尤其不能重复提交查询向量。
  const revision = useMemo(() => JSON.stringify(
    (selection.length ? selection : [...byId.keys()].sort()).map((id) => [id, byId.get(id)?.index_mode]),
  ), [selection, byId])

  // 新范围绘制前取消上轮请求并解锁表单。快速按回车时不能由旧请求吞掉或取消新检索。
  useLayoutEffect(() => {
    setResult(null)
    setError('')
    setBusy('')
    onOpen({})
    return () => {
      active.current?.abort()
      active.current = null
    }
  }, [revision, selection, onOpen])

  const reset = () => {
    active.current?.abort()
    active.current = null
    setBusy('')
    setResult(null)
    setError('')
    onOpen({})
  }
  const canSubmit = !busy && !missing && documents.length > 0 && query.trim().length > 0
  const run = async (useSemantic) => {
    if (!canSubmit || active.current) return
    reset()
    const controller = new AbortController()
    active.current = controller
    setBusy(useSemantic ? 'semantic' : 'keyword')
    try {
      const data = await retrievePassages(query.trim(), selection.length ? selection : undefined,
        useSemantic, controller.signal)
      if (controller.signal.aborted) return
      setResult(data)
      if (data.hits.length) onOpen(hitTarget(data.hits[0]))
    } catch (err) {
      if (controller.signal.aborted) return
      if (err.status === 404) setError('所选资料不可用，请返回列表重新选择。')
      else setError('未能完成查找，请检查网络后重试。')
    } finally {
      if (active.current === controller) {
        active.current = null
        setBusy('')
      }
    }
  }

  return (
    <section aria-label="片段检索" className="flex min-h-0 flex-1 flex-col">
      <div className="space-y-3 px-3.5 pt-3 pb-2">
        <div className="flex items-center justify-between gap-2 text-xs">
          <button type="button" onClick={onBack} className="inline-flex items-center gap-1 rounded-lg py-1 text-[#D4D4D4] hover:text-white">
            <ArrowLeft className="h-4 w-4" />返回资料列表
          </button>
          <span className="text-[#B4B4B4]">{selection.length ? `已选 ${selection.length} 份` : '全部资料'}</span>
        </div>
        <form onSubmit={(e) => { e.preventDefault(); run(false) }} className="space-y-2.5">
          <SearchField value={query} onChange={(v) => { reset(); setQuery(v) }}
            autoFocus label="输入关键词或问题" maxLength={240} />
          <div className="flex gap-2 text-xs">
            <button type="submit" disabled={!canSubmit}
              className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-full bg-[#ECECEC] px-2 py-2 font-medium text-[#171717] hover:bg-white disabled:opacity-50">
              <Search className="h-3.5 w-3.5" />关键词查找
            </button>
            {semantic && (
              <button type="button" disabled={!canSubmit} onClick={() => run(true)}
                className="flex-1 rounded-full border border-[#515151] px-2 py-2 hover:bg-white/10 disabled:opacity-50">
                加入语义检索
              </button>
            )}
          </div>
        </form>
        <div className="space-y-1 px-1 text-xs leading-relaxed text-[#B4B4B4]">
          {missing ? <p role="alert">所选资料已变化，请返回列表重新选择。</p> : (
            <>
              <p>回车只查关键词，不调用模型。</p>
              {semantic && <p>语义检索会向向量服务发送查询词，可能收费。</p>}
            </>
          )}
        </div>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto px-2.5 pb-3">
        <div aria-live="polite" className="px-2 pt-1 pb-2 text-xs leading-relaxed text-[#B4B4B4]">
          {busy && (
            <div className="flex items-center gap-1.5">
              <Loader2 className="h-3.5 w-3.5 animate-spin" />查找中…
              <button type="button" className="ml-auto underline" onClick={() => {
                reset()
                if (busy === 'semantic') setError('已停止等待，发出的请求仍可能产生费用。')
              }}>停止等待</button>
            </div>
          )}
          {error && <p role="alert" className="text-amber-200">{error}</p>}
          {result && (
            <>
              <p>{status[result.semantic]}</p>
              <p className="mt-1 text-[#ECECEC]">{result.hits.length
                ? `相关片段 · ${result.hits.length} 条` : '没有匹配的片段，请换个关键词。'}</p>
            </>
          )}
        </div>
        {result?.hits.map((hit) => {
          const current = hit.doc_id === target.id && hit.chunk_index === target.chunk
          const name = byId.get(hit.doc_id)?.filename || hit.filename
          return (
            <div key={`${hit.doc_id}-${hit.chunk_index}`} className="relative">
              <button type="button"
                aria-label={`打开 ${name} 片段 ${hit.chunk_index}`} aria-current={current}
                className={`mb-1 block w-full rounded-xl px-3 py-3 text-left ${current ? 'bg-[#343434]' : 'hover:bg-[#2A2A2A]'}`}
                onClick={() => onOpen(hitTarget(hit), true)}>
                <span className="block truncate pr-7 text-sm font-medium text-[#ECECEC]" title={name}>{name}</span>
                <span className="mt-1 block text-xs text-[#B4B4B4]">片段 {hit.chunk_index}{pdfSuffix(hit)} · {method[hit.match_mode]}</span>
                <span className="mt-1.5 line-clamp-3 break-all text-xs leading-relaxed text-[#D4D4D4]">
                  <Highlight text={preview(hit)} term={hit.matched_terms} />
                </span>
              </button>
              <div className="absolute top-1.5 right-1.5">
                <PickPassage item={{ ...hit, filename: name }} compact />
              </div>
            </div>
          )
        })}
      </div>
    </section>
  )
}
