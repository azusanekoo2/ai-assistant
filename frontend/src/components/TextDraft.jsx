import { useMemo, useState } from 'react'
import { Download, FileSearch } from 'lucide-react'
import { draftBody, draftDocument } from '../textDraft'
import { saveTextDraft } from '../download'
import { Modal, primary } from './LibraryControls'

const control = 'rounded-xl border border-[#4B4B4B] bg-[#2F2F2F] px-3 py-2.5 text-sm text-[#ECECEC] outline-none focus:border-[#AFAFAF]'
const quiet = 'rounded-full px-2 py-2 text-sm text-[#D4D4D4] hover:text-white disabled:opacity-40'

export function TextDraft({ value, onChange, onCheck, onClose }) {
  const { title, format, text } = value
  const [failed, setFailed] = useState(false)
  const body = useMemo(() => draftBody(text), [text])
  const { file, error } = useMemo(() => draftDocument(title, format, body), [title, format, body])
  const update = (fields) => {
    setFailed(false)
    onChange({ ...value, ...fields })
  }
  const save = () => {
    try {
      saveTextDraft(file)
      setFailed(false)
    } catch {
      setFailed(true)
    }
  }

  return (
    <>
      <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-4 py-4 text-sm md:px-6">
        <p className="text-xs leading-relaxed text-[#C9C9C9]">
          输入时只保留在当前窗口。点击「检查文字」会上传至应用服务器解析和查重，检查不入库，不调用模型。
        </p>
        <div className="grid grid-cols-[minmax(0,1fr)_auto] items-end gap-2.5">
          <label className="flex min-w-0 flex-col gap-2">
            资料名称
            <input type="text" autoComplete="off" spellCheck={false} className={control} autoFocus
              placeholder="例如，十二月会议纪要" value={title} onChange={(e) => update({ title: e.target.value })} />
          </label>
          <label className="flex flex-col gap-2">
            保存格式
            <select className={`${control} max-[390px]:px-1.5`} value={format} onChange={(e) => update({ format: e.target.value })}>
              <option value="txt">纯文本 .txt</option>
              <option value="md">Markdown .md</option>
            </select>
          </label>
        </div>
        <div className="flex min-h-28 flex-1 flex-col gap-2 md:min-h-40">
          <div className="flex items-center justify-between gap-2">
            <label htmlFor="draft-text">正文</label>
            <span className="text-xs text-[#BABABA] tabular-nums">
              UTF-8 · {body.blob ? `${body.blob.size.toLocaleString('zh-CN')} 字节` : '最多 10 MiB'}
            </span>
          </div>
          <textarea id="draft-text" className={`${control} min-h-0 flex-1 resize-none leading-6`}
            spellCheck={false} autoComplete="off" autoCapitalize="off" autoCorrect="off"
            value={text} onChange={(e) => update({ text: e.target.value })} placeholder="粘贴或输入要加入资料库的文字…" />
        </div>
        <p aria-live="polite" className={`text-xs leading-relaxed [overflow-wrap:anywhere] ${failed || (error && (title || text)) ? 'text-amber-200' : 'text-[#C9C9C9]'}`}>
          {failed ? '未能下载，请手动复制保存。' : error || `将保存为 ${file.name}`}
        </p>
      </div>
      <footer className="shrink-0 space-y-2 border-t border-[#383838] px-4 py-3 md:px-6">
        <p className="text-xs leading-relaxed text-[#BABABA]">
          刷新、退出或确认导入会清空草稿。可先下载未加密的副本。
        </p>
        <div className="flex flex-wrap items-center justify-between gap-1.5">
          <button type="button" onClick={onClose} className={quiet}>取消</button>
          <button type="button" onClick={save} disabled={!file} className={`${quiet} ml-auto inline-flex items-center gap-1`}>
            <Download className="hidden h-4 w-4 min-[380px]:inline" />下载副本
          </button>
          <button type="button" onClick={() => onCheck(file)} disabled={!file} className={primary}>
            <FileSearch className="hidden h-4 w-4 min-[380px]:inline" />检查文字
          </button>
        </div>
      </footer>
    </>
  )
}

export function DiscardDraft({ onReturn, onDiscard }) {
  return (
    <Modal titleId="discard-text" onClose={onReturn} className="w-[360px] max-w-[92vw] rounded-2xl">
      <div className="space-y-4 p-5">
        <h2 id="discard-text" className="text-[22px] font-semibold">放弃这份草稿？</h2>
        <p className="text-sm leading-6 text-[#C9C9C9]">文字还没有导入资料库，关闭后无法恢复。</p>
        <div className="flex justify-end gap-2">
          <button type="button" className={primary} onClick={onReturn}>返回草稿</button>
          <button type="button" className={`${quiet} text-rose-200`} onClick={onDiscard}>放弃草稿</button>
        </div>
      </div>
    </Modal>
  )
}
