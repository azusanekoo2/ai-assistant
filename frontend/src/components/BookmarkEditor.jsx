import { pdfPages } from '../pdfPages'
import { useEffect, useRef, useState } from 'react'
import { Bookmark, Loader2, X } from 'lucide-react'
import { bookmarkAt, NOTE_LIMIT, removeBookmark, saveBookmark } from '../api/bookmarks'
import CopyButton from './CopyButton'
import { iconButton, Modal, primary } from './LibraryControls'

function Confirmation({ removing, onConfirm, onBack, saving }) {
  return (
    <div className="space-y-4">
      <p className="text-sm leading-relaxed text-[#D4D4D4]">
        {removing ? '收藏、备注和未保存的修改都会移除。原文和对话会保留。' : '关闭后无法恢复这次修改。'}
      </p>
      <div className="flex justify-end gap-2">
        <button type="button" onClick={onBack} disabled={saving} className="rounded-full px-4 py-2 text-sm hover:bg-white/10">继续编辑</button>
        <button type="button" disabled={saving} onClick={onConfirm}
          className="rounded-full bg-red-600 px-4 py-2 text-sm text-white hover:bg-red-500 disabled:opacity-50">
          {removing ? '确认移除' : '放弃修改'}
        </button>
      </div>
    </div>
  )
}

export default function BookmarkEditor({ identity, docId, index, initial, onClose, onChange }) {
  const [item, setItem] = useState(null)
  const [draft, setDraft] = useState('')
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState(null)
  const [confirm, setConfirm] = useState(null)
  const [request, setRequest] = useState({ review: false })
  const activeSignal = useRef(null)

  useEffect(() => {
    const active = new AbortController()
    // 先读取、后提交的整个编辑过程都属于打开弹窗时的登录。
    const signal = AbortSignal.any([active.signal, identity])
    activeSignal.current = signal
    setLoading(true)
    setError(null)
    setItem(null)
    bookmarkAt(docId, index, signal).then((latest) => {
      if (signal.aborted) return
      setItem(latest)
      if (!request.review) setDraft(latest.note || '')
    }).catch((err) => {
      if (!signal.aborted) setError(err)
    }).finally(() => {
      if (!signal.aborted) setLoading(false)
    })
    return () => active.abort()
  }, [docId, index, request, identity])

  const note = item?.note || ''
  const dirty = draft.trim() !== note
  const length = Array.from(draft).length
  const tooLong = length > NOTE_LIMIT
  const conflict = error?.status === 409 || error?.status === 404
  const review = request.review && item && dirty
  const finish = () => {
    // 从其他页面读到了更新、删除或重建的收藏时，即使没再提交也要同步标记。
    if (item && (!initial || initial.id !== item.id || initial.revision !== item.revision)) {
      onChange(item.id ? { chunk_index: index, has_note: !!item.note } : null)
    } else if (!item && error?.status === 404) onChange(null, true)
    onClose()
  }
  const close = () => {
    if (saving) return
    if (confirm) setConfirm(null)
    else if (dirty) setConfirm('discard')
    else finish()
  }

  const submit = async (removing) => {
    const signal = activeSignal.current
    if (loading || saving || !item || signal?.aborted || conflict || (!removing && (tooLong || (item.id && !dirty)))) return
    setSaving(true)
    setError(null)
    try {
      const result = removing ? await removeBookmark(item, signal) : await saveBookmark(item, draft, signal)
      if (signal.aborted) return
      onChange(removing ? null : { chunk_index: index, has_note: !!result.note })
      onClose()
    } catch (err) {
      if (!signal.aborted) {
        setConfirm(null)
        setError(err)
      }
    } finally {
      if (!signal.aborted) setSaving(false)
    }
  }
  const title = confirm === 'remove' ? '移除收藏？' : confirm === 'discard' ? '放弃未保存的备注？'
    : item?.id ? '编辑收藏' : '收藏片段'
  const submitText = !item?.id ? '保存收藏' : review ? '用我的备注更新' : '保存修改'

  return (
    <Modal titleId="bookmark-editor" onClose={close} className="w-[480px] max-w-[94vw] rounded-3xl">
      <div className="max-h-[92dvh] space-y-4 overflow-y-auto p-5 sm:p-6">
        <header className="flex items-center justify-between gap-2">
          <h2 id="bookmark-editor" className="text-[22px] font-semibold">{title}</h2>
          <button type="button" title="关闭收藏编辑" className={iconButton} disabled={saving} onClick={close}>
            <X className="h-5 w-5" />
          </button>
        </header>
        {confirm ? (
          <Confirmation removing={confirm === 'remove'} saving={saving} onBack={close}
            onConfirm={() => confirm === 'remove' ? submit(true) : finish()} />
        ) : (
          <>
            {loading && <Loader2 role="status" aria-label="核对收藏" className="mx-auto h-5 w-5 animate-spin" />}
            {item && (
              <div className="space-y-2">
                <p className="flex gap-2 text-xs text-[#B4B4B4]">
                  <span className="truncate" title={item.filename}>{item.filename}</span><span className="shrink-0">片段 {index}</span>
                </p>
                {item.pdf_pages && <p className="break-all text-xs text-[#B4B4B4]">{pdfPages(item.pdf_pages)}</p>}
                <blockquote className="max-h-28 overflow-y-auto rounded-xl bg-[#2F2F2F] p-3 text-sm leading-relaxed whitespace-pre-wrap [overflow-wrap:anywhere]">{item.content}</blockquote>
              </div>
            )}
            {error && (
              <div className="space-y-1 text-sm leading-relaxed text-amber-200" role="alert">
                <p>{error.status ? error.message : '连接中断，请核对最新收藏后重试。'}</p>
                {(item || error.status !== 404) && (
                  <button type="button" className="underline" onClick={() => setRequest({ review: !!item || request.review })}>
                    {item ? '核对最新收藏' : '重试'}
                  </button>
                )}
              </div>
            )}
            {review && (
              <div className="space-y-1.5 rounded-xl border border-amber-200/40 p-3 text-xs leading-relaxed text-amber-200" role="status">
                {item.id ? (
                  <>
                    <p>最新备注</p>
                    <p className="max-h-28 overflow-auto whitespace-pre-wrap [overflow-wrap:anywhere]">{note || '没有备注'}</p>
                    <button type="button" className="underline" onClick={() => setDraft(note)}>采用最新备注</button>
                  </>
                ) : '原收藏已移除。下方保留了你的草稿，可以重新收藏。'}
              </div>
            )}
            {(item || request.review) && (
              <>
                <div className="space-y-1.5">
                  <div className="flex items-center justify-between text-xs text-[#B4B4B4]">
                    <label htmlFor="bookmark-note">私人备注（可选）</label>
                    <span className={`tabular-nums ${tooLong ? 'text-amber-200' : ''}`}>{length} / {NOTE_LIMIT}</span>
                  </div>
                  <textarea id="bookmark-note" rows={4} value={draft} disabled={saving || loading}
                    onChange={(event) => setDraft(event.target.value)} maxLength={2 * NOTE_LIMIT} aria-invalid={tooLong} autoComplete="off" spellCheck={false} placeholder="记下重点或待核对的内容"
                    className="w-full resize-y rounded-xl border border-[#555] bg-[#292929] px-3 py-2.5 text-sm leading-relaxed focus:border-[#AFAFAF] focus:outline-none" />
                  <div className="flex items-center justify-between gap-2 text-xs text-[#B4B4B4]">
                    {tooLong ? <span role="alert" className="text-amber-200">请删减 {length - NOTE_LIMIT} 个字符后再保存。</span>
                      : <span>备注仅本人可见，不用于模型问答。</span>}
                    {draft && <CopyButton text={draft} label="复制备注" iconOnly />}
                  </div>
                </div>
                <div className="flex flex-wrap items-center justify-end gap-2">
                  {item?.id && (
                    <button type="button" disabled={saving || conflict} onClick={() => setConfirm('remove')}
                      className="mr-auto rounded-lg px-2 py-2 text-sm text-rose-300 hover:bg-white/5 disabled:opacity-50">移除收藏</button>
                  )}
                  <button type="button" disabled={saving || !item || conflict || tooLong || (!!item.id && !dirty)} className={primary}
                    onClick={() => submit(false)}>
                    {saving ? <Loader2 className="h-4 w-4 animate-spin" /> : <Bookmark className="h-4 w-4" />}
                    {submitText}
                  </button>
                </div>
              </>
            )}
          </>
        )}
      </div>
    </Modal>
  )
}
