import { useEffect, useRef, useState } from 'react'
import { ChevronDown, Download, Loader2 } from 'lucide-react'
import { exportSession } from '../api/chat'
import { identitySignal } from '../api/http'

function saveFile(file, format) {
  const url = URL.createObjectURL(file)
  try {
    const link = document.createElement('a')
    link.href = url
    const stamp = new Date().toISOString().slice(0, 19).replace(/[:-]/g, '') + 'Z'
    link.download = `conversation-${stamp}.${format}`
    link.click()
  } finally {
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  }
}

export default function SessionExport({ session, disabled, changed, setExporting, onConflict }) {
  const [open, setOpen] = useState(false)
  const [includeSources, setIncludeSources] = useState(false)
  const [format, setFormat] = useState(null)
  const [error, setError] = useState(false)
  const [started, setStarted] = useState(false)
  const active = useRef(null)
  useEffect(() => () => active.current?.abort(), [])

  const download = async (kind) => {
    if (active.current || disabled || changed) return
    const controller = new AbortController()
    active.current = controller
    setExporting(true)
    setFormat(kind)
    setError(false)
    setStarted(false)
    try {
      const signal = identitySignal(AbortSignal.any([controller.signal, AbortSignal.timeout(120_000)]))
      const file = await exportSession(session.id, session.revision, kind, includeSources, signal)
      signal.throwIfAborted()
      saveFile(file, kind)
      setStarted(true)
    } catch (err) {
      if (err.name === 'AbortError' || controller.signal.aborted) return
      if (err.status === 404 || err.status === 409) onConflict(err)
      else setError(true)
    } finally {
      if (active.current === controller) {
        active.current = null
        setExporting(false)
        setFormat(null)
      }
    }
  }

  const toggle = () => {
    setOpen(!open)
    setIncludeSources(false)
    setError(false)
    setStarted(false)
  }
  return (
    <div className="rounded-xl border border-[#424242] text-sm">
      <button type="button" className="flex w-full items-center gap-2 px-3 py-2.5"
        aria-expanded={open} aria-controls="export-options" onClick={toggle} disabled={!!format}>
        <Download className="h-4 w-4 text-[#B4B4B4]" />
        导出对话
        <ChevronDown className={`ml-auto h-4 w-4 text-[#B4B4B4] ${open ? 'rotate-180' : ''}`} />
      </button>
      {open && (
        <div id="export-options" className="space-y-3 px-3 pb-3">
          <p className="text-xs leading-relaxed text-[#B4B4B4]">
            导出全部已保存的消息，不含草稿。文件未加密，请妥善保管。
          </p>
          <label className="flex items-start gap-2 text-xs leading-relaxed">
            <input type="checkbox" className="mt-0.5 h-4 w-4 shrink-0 accent-white" disabled={!!format || disabled}
              checked={includeSources} onChange={(e) => { setIncludeSources(e.target.checked); setStarted(false) }} />
            附上资料范围和引用片段，含已删除文档的历史引用及网页摘录
          </label>
          <div className="flex flex-wrap gap-2">
            {['txt', 'json'].map((kind) => (
              <button type="button" key={kind} onClick={() => download(kind)} disabled={!!format || disabled || changed}
                className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-full bg-[#383838] px-3 py-2 whitespace-nowrap hover:bg-[#474747] disabled:opacity-50">
                {format === kind && <Loader2 className="h-4 w-4 animate-spin" />}
                下载 {kind.toUpperCase()}
              </button>
            ))}
          </div>
          {format && (
            <div className="flex items-center justify-between text-xs">
              <span role="status">正在生成文件…</span>
              <button type="button" className="p-1 underline" onClick={() => active.current?.abort()}>取消导出</button>
            </div>
          )}
          {changed && <p className="text-xs text-amber-200">请先保存修改，再导出对话。</p>}
          {error && <p role="alert" className="text-xs text-amber-200">导出失败，请稍后重新下载。</p>}
          {started && !changed && <p role="status" className="text-xs text-[#B4B4B4]">已请求下载，请查看浏览器下载记录。</p>}
        </div>
      )}
    </div>
  )
}
