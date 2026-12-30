import { useEffect, useRef, useState } from 'react'
import { Loader2, Pin, Trash2, X } from 'lucide-react'
import { deleteSession, editSession, fetchSessionDetails } from '../api/chat'
import SessionExport from './SessionExport'
import { iconButton, Modal, primary } from './LibraryControls'

export default function SessionDialog({
  session, canEdit, canExport, hasDraft, generating, onSaved, onDeleted, onClose, onRefresh,
}) {
  const [details, setDetails] = useState(null)
  const [title, setTitle] = useState('')
  const [pinned, setPinned] = useState(false)
  const [removing, setRemoving] = useState(false)
  const [saving, setSaving] = useState(false)
  const [exporting, setExporting] = useState(false)
  const [error, setError] = useState(null)
  const [retry, setRetry] = useState(0)
  const active = useRef(null)
  const id = session.id

  useEffect(() => {
    const controller = new AbortController()
    active.current = controller
    setDetails(null)
    setExporting(false)
    setError(null)
    setRemoving(false)
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(12_000)])
    const load = async () => {
      try {
        const data = canEdit ? await fetchSessionDetails(id, signal) : session
        if (controller.signal.aborted) return
        setDetails(data)
        setTitle(data.title)
        setPinned(Boolean(data.pinned))
      } catch (err) {
        if (!controller.signal.aborted) setError(err)
      }
    }
    load()
    return () => controller.abort()
  }, [id, retry, canEdit, session])

  const stale = error?.status === 409 || error?.status === 404
  const changed = details && (title.trim() !== details.title || pinned !== details.pinned)
  const busy = saving || exporting || generating
  const canSave = !busy && !stale && title.trim() && changed
  const close = () => {
    if (saving) return
    if (removing) setRemoving(false)
    else onClose()
  }
  const save = async (remove) => {
    if (busy || stale || !details || (!remove && !canSave)) return
    const controller = active.current
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(15_000)])
    setSaving(true)
    setError(null)
    try {
      if (remove) {
        await deleteSession(id, details.revision, signal)
        if (!controller.signal.aborted) onDeleted(id)
      } else {
        const next = await editSession(id, { title: title.trim(), pinned, revision: details.revision }, signal)
        if (!controller.signal.aborted) onSaved(next)
      }
    } catch (err) {
      if (!controller.signal.aborted) {
        setError(err)
        if (err.status === 404 || err.status === 409) onRefresh()
      }
    } finally {
      if (!controller.signal.aborted) setSaving(false)
    }
  }

  return (
    <Modal className="w-[420px] max-w-[92vw] rounded-3xl" titleId="session-title" onClose={close}>
      <div className="max-h-[90dvh] space-y-4 overflow-y-auto p-5 sm:p-6">
        <div className="flex items-center justify-between gap-3">
          <h2 id="session-title" className="text-[22px] font-semibold">{removing ? '删除对话？' : '管理对话'}</h2>
          <button type="button" title="关闭" onClick={close} className={iconButton} disabled={saving}><X className="h-5 w-5" /></button>
        </div>
        {!details && !error && <Loader2 role="status" aria-label="加载对话信息" className="mx-auto h-5 w-5 animate-spin" />}
        {error && (
          <p role="alert" className="text-sm leading-relaxed text-amber-200">
            {error.status ? error.message : '连接中断，请刷新核对最新对话。'}
            {error.status !== 404 && <button type="button" className="ml-2 underline" disabled={saving || exporting}
              onClick={() => setRetry((v) => v + 1)}>刷新对话信息</button>}
          </p>
        )}
        {generating && <p className="text-xs text-[#B4B4B4]">请等待当前回答结束或停止生成后再操作。</p>}
        {details && (
          <>
            {removing ? (
              <>
                <p className="break-all text-sm leading-relaxed text-[#D4D4D4]">
                  将永久删除「{details.title}」{details.message_count != null && `及其中的 ${details.message_count} 条消息`}。
                  {hasDraft && '未发送的草稿也会丢失。'}资料库中的文件会保留。
                </p>
                <div className="flex justify-end gap-2">
                  <button type="button" disabled={saving} onClick={close} className="rounded-full px-4 py-2 text-sm hover:bg-[#383838]">取消</button>
                  <button type="button" disabled={saving || stale || generating} onClick={() => save(true)}
                    className="inline-flex items-center gap-1.5 rounded-full bg-red-600 px-4 py-2 text-sm text-white hover:bg-red-500 disabled:opacity-50">
                    {saving && <Loader2 className="h-4 w-4 animate-spin" />}确认删除
                  </button>
                </div>
              </>
            ) : (
              <form className="space-y-4" onSubmit={(event) => { event.preventDefault(); if (canEdit) save(false) }}>
                {canEdit ? (
                  <>
                    <div>
                      <label className="mb-2 flex items-center justify-between text-xs text-[#B4B4B4]" htmlFor="session-name">
                        <span>对话标题</span><span>{details.message_count} 条消息</span>
                      </label>
                      <input id="session-name" aria-label="对话标题" value={title} maxLength={80} autoFocus
                        onChange={(e) => setTitle(e.target.value)} disabled={busy}
                        className="w-full rounded-xl border border-[#555] bg-[#2F2F2F] px-3 py-2.5 text-sm focus:border-[#AFAFAF] focus:outline-none" />
                    </div>
                    <label className="flex items-center gap-2 text-sm">
                      <input type="checkbox" checked={pinned} onChange={(e) => setPinned(e.target.checked)}
                        disabled={busy} className="h-4 w-4 accent-white" />
                      <Pin className="h-3.5 w-3.5 text-[#B4B4B4]" />置顶对话
                    </label>
                  </>
                ) : <p className="break-all text-sm text-[#D4D4D4]">{details.title}</p>}
                {canExport && details.revision && (
                  <SessionExport key={details.revision} session={details} changed={changed} disabled={saving || generating || stale}
                    setExporting={setExporting} onConflict={(err) => { setError(err); onRefresh() }} />
                )}
                <div className="flex items-center justify-between gap-2">
                  <button type="button" disabled={busy || stale}
                    className="inline-flex items-center gap-1.5 rounded-xl px-2 py-2 text-sm text-rose-300 hover:bg-white/5 disabled:opacity-50"
                    onClick={() => setRemoving(true)}>
                    <Trash2 className="h-4 w-4" />删除对话
                  </button>
                  {canEdit && <button type="submit" disabled={!canSave} className={primary}>
                    {saving && <Loader2 className="h-4 w-4 animate-spin" />}保存
                  </button>}
                </div>
              </form>
            )}
          </>
        )}
      </div>
    </Modal>
  )
}
