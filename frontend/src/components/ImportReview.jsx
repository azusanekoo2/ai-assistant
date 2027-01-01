import { pdfSuffix } from '../pdfPages'
import { useEffect, useMemo, useRef, useState } from 'react'
import { ChevronLeft, ChevronRight, FileSearch, Loader2, RefreshCw, X } from 'lucide-react'
import { DiscardDraft, TextDraft } from './TextDraft'
import { inspectFiles, summarizeReview } from '../importReview'
import { iconButton, Modal, primary } from './LibraryControls'

const PAGE = 8
const count = (n) => n.toLocaleString('zh-CN')

function disposition(row, mode) {
  const { option, checked, duplicateOf } = row
  if (option.status === 'completed') return `已存在「${option.filename}」，将跳过`
  if (option.status === 'pending') return '相同内容正在处理，请稍后刷新资料库'
  if (option.status === 'unavailable') return '向量服务不可用，可改用仅关键词'
  if (duplicateOf != null) return `与第 ${duplicateOf + 1} 份内容相同，勾选可改用本文件名`
  if (!checked) return '未选入本次导入'
  return mode === 'keyword' ? '仅关键词，不调用向量服务' : `预计 ${count(option.batches)} 批向量请求`
}

function FileRow({ row, mode, busy, onToggle }) {
  const { file, id, data, error, checked, eligible } = row
  const other = data?.options[mode === 'keyword' ? 'hybrid' : 'keyword']
  return (
    <article className="border-b border-[#383838] py-3.5 last:border-none">
      <div className="flex items-start gap-3">
        {!data && !error ? <Loader2 className="mt-1 h-4 w-4 shrink-0 animate-spin" /> : (
          <input type="checkbox" aria-label={`导入第 ${id + 1} 份 ${file.name}`} checked={Boolean(checked)}
            disabled={busy || !eligible} onChange={() => onToggle(row)}
            className="mt-1 h-4 w-4 shrink-0 cursor-pointer accent-white disabled:cursor-default disabled:opacity-40" />
        )}
        <div className="min-w-0 flex-1 space-y-1 text-xs leading-relaxed text-[#BABABA] [overflow-wrap:anywhere]">
          <h3 className="text-sm font-medium text-[#ECECEC]">{id + 1}. {file.name}</h3>
          {error && <p className="text-rose-200">{error}</p>}
          {data && (
            <>
              <p>{data.format}{data.pdf_page_count && ` · ${count(data.pdf_page_count)} 页`} · {count(data.characters)} 字符 · {count(data.chunk_count)} 个片段</p>
              <p className={checked ? 'text-[#ECECEC]' : ''}>{disposition(row, mode)}</p>
              {eligible && other.status === 'completed' && (
                <p className="text-amber-200">另一种索引已有「{other.filename}」。继续会单独保存一份。</p>
              )}
              {data.warnings.map((warning) => <p key={warning} className="text-amber-200">{warning}</p>)}
              <details className="mt-1" onToggle={(event) => {
                if (event.currentTarget.open) event.currentTarget.closest('article')?.scrollIntoView({ block: 'nearest' })
              }}>
                <summary className="cursor-pointer py-1 text-[#DCDCDC]">
                  查看样本 · {data.samples.length} 段
                </summary>
                <div className="space-y-3 py-2">
                  {data.samples.map((sample) => (
                    <div key={sample.chunk_index} className="rounded-xl bg-[#2D2D2D] px-3 py-2.5">
                      <span>片段 {sample.chunk_index}{pdfSuffix(sample)}</span>
                      <p className="mt-1.5 text-sm leading-6 whitespace-pre-wrap text-[#ECECEC]">{sample.content}</p>
                    </div>
                  ))}
                  {data.format === 'DOCX' && <p>只读正文和表格，跳过页眉、页脚、批注和图片。请核对自动编号与复杂排版。</p>}
                  {data.pdf_page_count && <p>这里的页码来自本次文件。复用时保留资料库中原文件的页码。</p>}
                  <p>切片合计 {count(data.index_characters)} 字符，包含相邻片段的重叠部分。</p>
                </div>
              </details>
            </>
          )}
        </div>
      </div>
    </article>
  )
}

export default function ImportReview({ library, backendInfo, onClose, textMode = false }) {
  const [mode, setMode] = useState(textMode || library.keywordOnly ? 'keyword' : 'hybrid')
  const [draft, setDraft] = useState(() => textMode ? { title: '', text: '', format: 'txt' } : null)
  const [discarding, setDiscarding] = useState(false)
  const [rows, setRows] = useState([])
  const [choices, setChoices] = useState(() => new Map())
  const [agreed, agree] = useState(false)
  const [page, setPage] = useState(0)
  const [batch, setBatch] = useState(0)
  const input = useRef(null)
  const current = useRef(null)
  const submitted = useRef(false)
  const summary = useMemo(() => summarizeReview(rows, mode, choices), [rows, mode, choices])
  const { entries, pending, failed, batches, chunks, items, models } = summary
  const busy = pending > 0
  const canApply = !busy && items.length > 0 && (!batches || agreed)
  const pages = Math.ceil(rows.length / PAGE)
  const editing = textMode && !rows.length
  const finish = () => {
    current.current?.abort()
    onClose()
  }
  const edit = () => {
    current.current?.abort()
    agree(false)
    setRows([])
  }
  const close = () => {
    if (!draft?.title && !draft?.text) return finish()
    if (busy) edit()
    setDiscarding(true)
  }
  useEffect(() => () => current.current?.abort(), [])

  const check = (files) => {
    if (!files.length || library.identity.aborted || submitted.current) return
    current.current?.abort()
    current.current = new AbortController()
    const signal = AbortSignal.any([library.identity, current.current.signal])
    setPage(0)
    setBatch((n) => n + 1)
    setChoices(new Map())
    agree(false)
    setRows(files.map((file, id) => ({ file, id })))
    inspectFiles(files, signal, (result) => {
      if (signal.aborted) return
      setRows((previous) => previous.map((row) => row.id === result.id ? result : row))
    }, { formats: library.formats })
  }
  const changeMode = (value) => {
    setMode(value)
    agree(false)
  }
  const toggle = (row) => {
    agree(false)
    setChoices((previous) => new Map(previous).set(row.data.group, row.checked ? null : row.id))
  }
  const submit = () => {
    if (!canApply || library.identity.aborted || submitted.current) return
    submitted.current = true
    library.queue.addReviewed(items)
    finish()
  }

  const drag = (event) => {
    event.stopPropagation()
    if (!textMode || event.dataTransfer.types.includes('Files')) event.preventDefault()
  }
  const dialog = (content) => (
    <Modal titleId="import-review" onClose={close}
      className="h-[84dvh] w-[680px] max-w-[94vw] rounded-3xl max-md:h-[94dvh] max-md:rounded-2xl">
      <div className="flex h-full min-h-0 flex-col" onDragOver={drag}
        onDrop={(event) => {
          drag(event)
          if (!textMode) check(Array.from(event.dataTransfer.files))
        }}>
        <header className="flex shrink-0 items-center gap-2 border-b border-[#383838] px-4 py-3 md:px-6">
          <FileSearch className="h-5 w-5" />
          <h2 id="import-review" className="mr-auto text-[22px] font-semibold">{editing ? '粘贴文字' : '导入前检查'}</h2>
          <button type="button" className={iconButton} onClick={close} title="关闭导入检查"><X className="h-5 w-5" /></button>
        </header>
        {content}
        {discarding && <DiscardDraft onReturn={() => setDiscarding(false)} onDiscard={finish} />}
      </div>
    </Modal>
  )

  if (editing) return dialog(
    <TextDraft value={draft} onChange={setDraft} onCheck={(file) => check([file])} onClose={close} />,
  )

  return dialog(
    <>
      <div className="min-h-0 flex-1 overflow-y-auto px-4 md:px-6" key={`${batch}-${page}`}>
        <div className="space-y-3 border-b border-[#383838] py-4 text-xs leading-relaxed text-[#C0C0C0]">
          <p>{textMode ? '检查不入库，不调用模型。确认导入会再次上传这份文字，并清空当前草稿。'
            : '选择或拖入文件后，将上传到应用服务器解析。检查不入库，不调用模型。确认导入会再次上传勾选的文件。'}</p>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
            {!textMode && (
              <input ref={input} type="file" multiple className="hidden" accept={library.formats.accept}
                onChange={(e) => { check(Array.from(e.target.files || [])); e.target.value = '' }} />
            )}
            <button type="button" className="rounded-full border border-[#555] px-3 py-2 text-sm text-[#ECECEC] hover:bg-[#333]"
              onClick={textMode ? edit : () => input.current?.click()} autoFocus={textMode}>
              {textMode ? '修改文字' : rows.length ? '重新选择文件' : '选择文件并检查'}
            </button>
            {rows.length > 0 ? (
              <button type="button" className="inline-flex items-center gap-1.5 py-2 hover:text-white disabled:opacity-40"
                disabled={busy} onClick={() => check(rows.map((r) => r.file))}>
                <RefreshCw className="h-3.5 w-3.5" />重新检查
              </button>
            ) : <span>{library.formats.label} · 单份最多 10 MB</span>}
          </div>
          <div role="group" aria-label="本批导入方式" className="flex gap-4 text-sm text-[#ECECEC]">
            {[['keyword', '仅关键词'], ['hybrid', '语义和关键词']].map(([value, label]) => (
              <label key={value} className="inline-flex cursor-pointer items-center gap-1.5">
                <input type="radio" name="review-mode" value={value} checked={mode === value}
                  disabled={value === 'hybrid' && !backendInfo.embeddingConfigured}
                  className="h-4 w-4 accent-white" onChange={() => changeMode(value)} />{label}
              </label>
            ))}
          </div>
          {!backendInfo.embeddingConfigured && <p>未配置向量服务，可按关键词导入。</p>}
          {!rows.length && (
            <p>可查看解码结果、开头、中间和末尾的片段。同批内容相同的文件只选一份。已有相同索引或正在处理的文件将跳过。</p>
          )}
        </div>
        <section aria-label="文件检查结果" aria-busy={busy}>
          {entries.slice(page * PAGE, (page + 1) * PAGE).map((row) => (
            <FileRow key={row.id} row={row} mode={mode} onToggle={toggle} busy={busy} />
          ))}
        </section>
      </div>
      <footer className="shrink-0 space-y-2 border-t border-[#383838] px-4 py-3 text-xs leading-relaxed text-[#C9C9C9] md:px-6">
        <div className="flex items-center justify-between gap-2">
          <div role="status" className="tabular-nums">
            {busy ? `已检查 ${rows.length - pending} / ${rows.length} 份` :
              `已选 ${items.length} / ${rows.length} 份 · ${count(chunks)} 个片段`}
            {failed > 0 && <span className="ml-2 text-amber-200">{failed} 份失败</span>}
          </div>
          {pages > 1 && (
            <div className="flex shrink-0 items-center gap-1">
              <button type="button" title="上一页文件" onClick={() => setPage(page - 1)} disabled={!page}
                className={iconButton}><ChevronLeft className="h-4 w-4" /></button>
              {page + 1} / {pages}
              <button type="button" title="下一页文件" onClick={() => setPage(page + 1)} disabled={page >= pages - 1}
                className={iconButton}><ChevronRight className="h-4 w-4" /></button>
            </div>
          )}
        </div>
        {!busy && batches > 0 && (
          <label className="flex cursor-pointer items-start gap-2 text-amber-100 [overflow-wrap:anywhere]">
            <input type="checkbox" checked={agreed} onChange={(e) => agree(e.target.checked)}
              className="mt-0.5 h-4 w-4 shrink-0 accent-white" />
            同意将所选文件的切片发给 {models.join('、')}。预计 {count(batches)} 批，可能收费，重试可能增加用量。
          </label>
        )}
        <div className="flex items-center justify-between gap-3">
          <button type="button" onClick={busy && textMode ? edit : close}
            className="px-1 py-2 text-sm hover:text-white">{busy ? '停止检查' : '取消'}</button>
          <button type="button" onClick={submit} className={primary} disabled={!canApply}>确认导入 {items.length} 份</button>
        </div>
      </footer>
    </>,
  )
}
