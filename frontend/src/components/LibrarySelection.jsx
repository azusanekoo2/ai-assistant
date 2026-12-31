import { useState } from 'react'
import { ChevronUp, FileText, X } from 'lucide-react'
import { fileMeta, iconButton, Modal, primary } from './LibraryControls'

export default function LibrarySelection({ ids, limit, check, onRemove, onOpen }) {
  const [open, setOpen] = useState(false)
  const label = <span className="whitespace-nowrap font-medium text-[#ECECEC]">已选 {ids.length} / {limit}</span>
  if (!ids.length) return label
  const byId = new Map(check.available.map((d) => [d.id, d]))
  return (
    <>
      <button type="button" aria-label="核对已选资料" aria-haspopup="dialog"
        onClick={() => setOpen(true)} className="inline-flex items-center gap-1 rounded-md py-1 transition-colors hover:bg-white/10">
        {label}<ChevronUp className="h-3.5 w-3.5" />
      </button>
      {open && (
        <Modal titleId="library-selection" onClose={() => setOpen(false)} className="w-[440px] max-w-[94vw] rounded-2xl">
          <div className="flex max-h-[90dvh] flex-col p-4 text-[#ECECEC]">
            <div className="mb-2 flex items-center justify-between">
              <h3 id="library-selection" className="text-lg font-semibold">已选资料</h3>
              <button type="button" aria-label="关闭已选资料" className={iconButton} onClick={() => setOpen(false)}>
                <X className="h-4 w-4" />
              </button>
            </div>
            <p className="mb-2 text-xs text-[#B4B4B4]">按选择顺序列出，包含其他页和筛选外的资料。点文件名可看原文。</p>
            {check.error && (
              <p role="alert" className="py-2 text-xs text-amber-200">
                资料核对失败。<button type="button" className="underline" onClick={check.reload}>重试</button>
              </p>
            )}
            <ol className="min-h-0 flex-1 divide-y divide-[#383838] overflow-y-auto">
              {ids.map((id, i) => {
                const doc = byId.get(id)
                return (
                  <li key={id} className="flex items-center gap-2 py-1">
                    <span className="text-xs text-[#B4B4B4] tabular-nums">{i + 1}</span>
                    <button type="button" disabled={!doc} className="min-w-0 flex-1 rounded-lg px-2 py-2 text-left enabled:hover:bg-white/5"
                      onClick={() => { setOpen(false); onOpen(doc) }}>
                      {doc ? (
                        <>
                          <span className="block break-all text-sm">{doc.filename}</span>
                          <span className="mt-1 flex items-center gap-1 text-xs text-[#B4B4B4]">
                            <FileText className="h-3 w-3" />{fileMeta(doc)}
                          </span>
                        </>
                      ) : <span className="text-xs text-amber-200">{check.pending ? '核对中…' : check.error ? '尚未核对' : '资料已失效'}</span>}
                    </button>
                    <button type="button" aria-label={`移除第 ${i + 1} 份已选资料`} className={iconButton}
                      onClick={() => { if (ids.length === 1) setOpen(false); onRemove(id) }}>
                      <X className="h-4 w-4" />
                    </button>
                  </li>
                )
              })}
            </ol>
            <div className="mt-3 flex justify-end">
              <button type="button" className={primary} onClick={() => setOpen(false)}>完成</button>
            </div>
          </div>
        </Modal>
      )}
    </>
  )
}
