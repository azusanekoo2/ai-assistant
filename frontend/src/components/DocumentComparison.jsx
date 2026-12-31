import { pdfSuffix } from '../pdfPages'
import { useEffect, useRef, useState } from 'react'
import { ArrowLeft, ArrowLeftRight, ChevronLeft, ChevronRight, Columns2, Loader2, X } from 'lucide-react'
import { COMPARISON_PAGE_SIZE, compareDocuments } from '../api/documents'
import { changedSpan, reverseComparison } from '../comparison'
import { iconButton, Modal } from './LibraryControls'
import DocumentReader from './DocumentReader'

const labels = { equal: '相同', changed: '变化', added: '新增', removed: '移除' }
const tones = { equal: 'text-[#B4B4B4]', changed: 'text-amber-200', added: 'text-emerald-200', removed: 'text-rose-200' }

function DocumentLabel({ name, doc }) {
  const date = new Date(doc.created_at)
  return (
    <div className="min-w-0">
      <p className="flex flex-wrap gap-x-2 text-xs text-[#B4B4B4]">
        <span>{name} · {doc.chunk_count} 段</span>
        <time dateTime={doc.created_at} title={date.toLocaleString('zh-CN')}>{date.toLocaleDateString('zh-CN')}</time>
      </p>
      <p className="mt-1 truncate text-sm font-medium" title={doc.filename}>{doc.filename}</p>
    </div>
  )
}

function Side({ left, doc, item, other, inspect }) {
  const name = left ? '基准' : '对照'
  if (!item) return <div className="hidden items-center justify-center text-xs text-[#A3A3A3] md:flex">{name}无对应片段</div>
  const [before, middle, after] = changedSpan(item.content, other?.content || '')
  const color = left ? 'bg-rose-400/20 text-rose-100' : 'bg-emerald-400/20 text-emerald-100'
  return (
    <div className="min-w-0 space-y-2.5 rounded-xl bg-[#2D2D2D] p-3.5">
      <div className="flex items-center justify-between gap-2 text-xs text-[#B4B4B4]">
        <span className="min-w-0 break-all">{name} · 片段 {item.chunk_index}{pdfSuffix(item)}</span>
        <button type="button" className="py-1 text-[#ECECEC] underline-offset-2 hover:underline"
          aria-label={`查看${name}原文片段 ${item.chunk_index}`} onClick={() => inspect({ id: doc.id, index: item.chunk_index, name })}>
          查看原文
        </button>
      </div>
      <p className="text-sm leading-6 whitespace-pre-wrap [overflow-wrap:anywhere]">
        {before}{middle && <mark className={`rounded-sm ${color}`}>{middle}</mark>}{after}
      </p>
    </div>
  )
}

function CompareRows({ data, inspect }) {
  return (
    <>
      <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs tabular-nums" role="status">
        {['changed', 'added', 'removed', 'equal'].map((key) => (
          <span key={key} className={tones[key]}>{labels[key]} {data.counts[key]}</span>
        ))}
      </div>
      <p className="mt-2 text-xs leading-relaxed text-[#B4B4B4]">
        按已保存的原文片段对比。切片位置或重叠部分变化可能影响相邻段落。
      </p>
      {data.simplified && (
        <p className="mt-1 text-xs leading-relaxed text-amber-200">重复片段较多，已采用简化对齐。请点「查看原文」核对上下文。</p>
      )}
      {!data.total && (
        <p className="px-3 py-12 text-center text-sm leading-relaxed text-[#D4D4D4]">
          原文片段和顺序相同。文件格式与版式未参与对比。
        </p>
      )}
      {data.rows.map(({ kind, left, right }) => (
        <article key={`${left?.chunk_index}-${right?.chunk_index}`} className="mt-4 border-t border-[#3D3D3D] pt-3.5">
          <h3 className={`mb-2 text-xs font-medium ${tones[kind]}`}>{labels[kind]}</h3>
          <div className="grid gap-2.5 md:grid-cols-2">
            <Side left doc={data.left} item={left} other={right} inspect={inspect} />
            <Side doc={data.right} item={right} other={left} inspect={inspect} />
          </div>
        </article>
      ))}
    </>
  )
}

export default function DocumentComparison({ ids, library, onClose }) {
  const [request, setRequest] = useState({ offset: 0, includeEqual: false })
  const [response, setResponse] = useState(null)
  const [reversed, setReversed] = useState(false)
  const [context, inspect] = useState(null)
  const scroll = useRef(null)
  const current = response?.request === request ? response : null
  // 翻页时保留文件名和筛选控件，正文只展示本次请求的响应。
  const header = response?.data && (reversed ? reverseComparison(response.data) : response.data)
  const data = current && header
  const error = current?.error

  useEffect(() => {
    const controller = new AbortController()
    if (scroll.current) scroll.current.scrollTop = 0
    compareDocuments(ids, request, controller.signal).then((data) => {
      if (!controller.signal.aborted) setResponse({ request, data })
    }).catch((error) => {
      if (!controller.signal.aborted) setResponse({ request, error })
    })
    return () => controller.abort()
  }, [ids, request])

  const page = (offset) => setRequest({ ...request, offset: Math.max(0, offset) })
  const handleClose = () => {
    if (error?.status === 404) library.refresh()
    onClose()
  }
  return (
    <Modal titleId="compare-title" onClose={handleClose}
      className="h-[86dvh] max-h-[94dvh] w-[960px] max-w-[96vw] rounded-3xl max-md:h-[94dvh] max-md:rounded-2xl">
      <div className="flex h-full min-h-0 flex-col">
        <header className="shrink-0 border-b border-[#3D3D3D] px-4 py-3 md:px-6 md:py-4">
          <div className="flex items-center gap-2.5">
            <Columns2 className="h-5 w-5" />
            <h2 id="compare-title" className="mr-auto text-[22px] font-semibold">对比资料</h2>
            <button type="button" title="互换基准与对照" disabled={!data} onClick={() => setReversed((v) => !v)}
              className={`${iconButton} inline-flex items-center gap-1.5 text-sm`}>
              <ArrowLeftRight className="h-4 w-4" /><span className="hidden sm:inline">互换</span>
            </button>
            <button type="button" title="关闭对比" className={iconButton} onClick={handleClose}><X className="h-5 w-5" /></button>
          </div>
          {header && (
            <div className="mt-3 grid grid-cols-2 gap-3">
              <DocumentLabel name="基准" doc={header.left} />
              <DocumentLabel name="对照" doc={header.right} />
            </div>
          )}
        </header>
        <section ref={scroll} aria-label="片段对比" aria-busy={!current}
          className="min-h-0 flex-1 overflow-y-auto px-4 py-4 md:px-6">
          {!current && <Loader2 role="status" aria-label="正在对比" className="mx-auto mt-10 h-5 w-5 animate-spin" />}
          {error && <div role="alert" className="space-y-3 py-10 text-center text-sm text-amber-200">
            <p>{error.status === 404 || error.status === 409 ? error.message : '暂时无法对比资料，请稍后重试。'}</p>
            {error.status === 404 ? (
              <button type="button" className="underline" onClick={handleClose}>返回并刷新资料</button>
            ) : (
              <button type="button" className="underline" onClick={() => page(request.offset)}>重试</button>
            )}
          </div>}
          {data && <CompareRows data={data} inspect={inspect} />}
        </section>
        <footer className="flex shrink-0 flex-wrap items-center justify-between gap-1.5 border-t border-[#3D3D3D] px-3 py-2 text-xs md:px-6 md:py-3">
          <label className="flex cursor-pointer items-center gap-2 py-1">
            <input type="checkbox" className="h-4 w-4 accent-white" checked={request.includeEqual} disabled={!!error}
              onChange={(e) => setRequest({ offset: 0, includeEqual: e.target.checked })} />
            显示全部片段
          </label>
          <div className="flex items-center gap-1">
            <button type="button" title="上一页对比" disabled={!data?.offset} className={iconButton}
              onClick={() => page(data.offset - COMPARISON_PAGE_SIZE)}><ChevronLeft className="h-4 w-4" /></button>
            <span className="tabular-nums" aria-live="polite">
              {!current ? '对比中…' : error ? '暂无结果' : data.total ? `${data.offset + 1}–${data.offset + data.rows.length} / ${data.total}` : '无差异'}
            </span>
            <button type="button" title="下一页对比" disabled={!data?.has_more} className={iconButton}
              onClick={() => page(data.offset + COMPARISON_PAGE_SIZE)}><ChevronRight className="h-4 w-4" /></button>
          </div>
        </footer>
      </div>
      {context && (
        <Modal titleId="comparison-context" onClose={() => inspect(null)}
          className="h-[86dvh] max-h-[90dvh] w-[680px] max-w-[92vw] rounded-2xl">
          <div className="flex h-full flex-col">
            <header className="flex items-center gap-3 border-b border-[#3D3D3D] px-4 py-3">
              <button type="button" className={iconButton} title="返回对比" onClick={() => inspect(null)}>
                <ArrowLeft className="h-4 w-4" />
              </button>
              <h2 id="comparison-context" className="text-lg font-semibold">{context.name}原文</h2>
            </header>
            <DocumentReader id={context.id} anchor={context.index} library={library} detail readOnly />
          </div>
        </Modal>
      )}
    </Modal>
  )
}
