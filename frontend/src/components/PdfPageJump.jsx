import { useEffect, useRef, useState } from 'react'
import { ChevronRight, Loader2, X } from 'lucide-react'
import { locatePdfPage } from '../api/documents'
import { pdfDestination } from '../pdfPages'
import { iconButton, Modal, primary } from './LibraryControls'

function JumpForm({ doc, onClose, onJump }) {
  const [input, setInput] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const active = useRef(null)
  const field = useRef(null)
  const count = doc.pdf_page_count
  const target = Number(input)
  const valid = /^\d+$/.test(input) && Number.isSafeInteger(target) && target > 0 && target <= count

  useEffect(() => {
    field.current?.focus()
    return () => active.current?.abort()
  }, [])

  const close = () => {
    active.current?.abort()
    onClose()
  }

  const submit = async (event) => {
    event.preventDefault()
    if (active.current || !valid) return
    const controller = new AbortController()
    active.current = controller
    setBusy(true)
    setError('')
    try {
      const result = await locatePdfPage(doc.id, target, controller.signal)
      if (controller.signal.aborted) return
      const index = pdfDestination(result, target, count, doc.chunk_count)
      if (index === null) {
        setError(`第 ${target} 页没有可提取的文字，可能是空白页或扫描页。`)
      } else if (index === undefined) {
        setError('页码与当前资料不符，请重新打开资料。')
      } else {
        onJump(index)
        onClose()
      }
    } catch (err) {
      if (!controller.signal.aborted) setError(err.status === 404
        ? '文档已删除或没有对应页码信息。' : '定位失败，请重试。')
    } finally {
      active.current = null
      if (!controller.signal.aborted) setBusy(false)
    }
  }

  return (
    <Modal titleId="pdf-jump-title" onClose={close} className="w-[350px] max-w-[94vw] rounded-2xl">
      <form onSubmit={submit} className="max-h-[88dvh] space-y-4 overflow-auto p-5 text-sm">
        <div className="flex items-center justify-between">
          <h3 id="pdf-jump-title" className="text-lg font-semibold">按 PDF 页码定位</h3>
          <button type="button" onClick={close} className={iconButton} title="关闭页码定位"><X className="h-4 w-4" /></button>
        </div>
        <p className="text-xs leading-relaxed text-[#B4B4B4]">按原文件从 1 开始数，封面和空白页也计入。定位到含该页文字的第一个片段。</p>
        <label className="flex items-center gap-2 text-[#ECECEC]">
          PDF 页码
          <input ref={field} inputMode="numeric" type="text" value={input} disabled={busy} maxLength={10}
            placeholder={`1–${count}`} aria-label="PDF 页码" aria-invalid={Boolean(input && !valid)}
            onChange={(e) => { setInput(e.target.value); setError('') }}
            className="min-w-0 flex-1 rounded-lg border border-[#515151] bg-[#292929] px-3 py-2 tabular-nums" />
          <span className="shrink-0 text-[#B4B4B4]">共 {count} 页</span>
        </label>
        {(error || (input && !valid)) && <p className="text-xs leading-relaxed text-amber-200" role="alert">
          {error || `请输入 1 至 ${count} 之间的整数。`}
        </p>}
        <div className="flex justify-end gap-2">
          <button type="button" className="rounded-full px-3 py-2 text-[#D4D4D4] hover:bg-white/10" onClick={close}>取消</button>
          <button type="submit" className={primary} disabled={!valid || busy}>
            {busy && <Loader2 className="h-4 w-4 animate-spin" />}定位原文
          </button>
        </div>
      </form>
    </Modal>
  )
}

export default function PdfPageJump({ doc, onJump }) {
  const [open, setOpen] = useState(false)
  if (!Number.isSafeInteger(doc?.pdf_page_count) || doc.pdf_page_count < 1) return null
  return (
    <>
      <button type="button" title="按 PDF 页码定位" aria-haspopup="dialog" onClick={() => setOpen(true)}
        className="inline-flex items-center gap-0.5 rounded-lg py-1 text-xs text-[#DCDCDC] hover:text-white">
        PDF 共 {doc.pdf_page_count} 页<ChevronRight className="h-3.5 w-3.5" />
      </button>
      {open && <JumpForm doc={doc} onJump={onJump} onClose={() => setOpen(false)} />}
    </>
  )
}
