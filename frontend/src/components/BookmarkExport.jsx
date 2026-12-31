import { useEffect, useRef, useState } from 'react'
import { Download, Loader2, X } from 'lucide-react'
import { exportBookmarks, previewBookmarks } from '../api/bookmarks'
import { saveFile } from '../download'
import { iconButton, Modal, primary } from './LibraryControls'

function Summary({ info, request }) {
  const selected = request.documentIds?.length
  const scope = selected ? `所选 ${selected} 份资料` : '全部资料'
  return (
    <div className="space-y-1.5 rounded-xl bg-[#2E2E2E] px-4 py-3">
      <p className="font-medium text-balance tabular-nums">{info.total} 条收藏 · {info.document_count} 份资料 · {info.note_count} 条备注</p>
      <p className="text-xs leading-relaxed text-[#C6C6C6] [overflow-wrap:anywhere]">
        {scope}{request.onlyNotes && ' · 仅看有备注'}{request.query.trim() && ` · 搜索「${request.query.trim()}」`}
      </p>
    </div>
  )
}

export default function BookmarkExport({ request, identity, onClose }) {
  const [info, setInfo] = useState(null)
  const [attempt, setAttempt] = useState(0)
  const [failure, setFailure] = useState('')
  const [format, setFormat] = useState('')
  const [includeContent, setContent] = useState(false)
  const [includeNotes, setNotes] = useState(false)
  const [started, setStarted] = useState(false)
  const active = useRef(null)
  const changed = useRef(false)

  useEffect(() => {
    const controller = new AbortController()
    const signal = AbortSignal.any([identity, controller.signal])
    active.current = controller
    previewBookmarks(request, signal).then((data) => {
      if (signal.aborted) return
      if (data.total !== request.total) changed.current = true
      setInfo(data)
    }).catch((err) => {
      if (signal.aborted) return
      if (err.status === 404) changed.current = true
      setFailure(err.status === 404 ? '部分所选资料已失效，请返回资料库重新选择。' : '无法核对导出范围。')
    }).finally(() => {
      if (active.current === controller) active.current = null
    })
    return () => {
      controller.abort()
      active.current?.abort()
    }
  }, [request, identity, attempt])

  const close = () => {
    active.current?.abort()
    onClose(changed.current)
  }

  const checkAgain = () => {
    setContent(false)
    setNotes(false)
    setInfo(null)
    setFailure('')
    setStarted(false)
    setAttempt((n) => n + 1)
  }

  const download = async (kind) => {
    if (active.current || !info?.plan_id) return
    const controller = new AbortController()
    const signal = AbortSignal.any([controller.signal, identity, AbortSignal.timeout(120_000)])
    active.current = controller
    setFormat(kind)
    setStarted(false)
    setFailure('')
    try {
      const file = await exportBookmarks(request, {
        plan: info.plan_id, format: kind, includeContent, includeNotes,
      }, signal)
      signal.throwIfAborted()
      saveFile(file, kind, 'bookmarks')
      setStarted(true)
    } catch (err) {
      if (controller.signal.aborted || identity.aborted) return
      if (err.status === 404 || err.status === 409) {
        changed.current = true
        setInfo(null)
        setFailure(err.status === 404 ? '部分所选资料已失效，请返回资料库重新选择。' : '收藏或资料已变化，请重新核对。')
      } else {
        setFailure('导出失败，请稍后重新下载。')
      }
    } finally {
      if (active.current === controller) {
        active.current = null
        setFormat('')
      }
    }
  }

  return (
    <Modal titleId="export-bookmarks" onClose={close} className="w-[424px] max-w-[94vw] rounded-2xl">
      <div className="max-h-[91dvh] space-y-4 overflow-y-auto p-5 text-sm">
        <div className="flex items-center justify-between">
          <h2 id="export-bookmarks" className="text-xl font-semibold">导出收藏</h2>
          <button type="button" title={format ? '取消下载' : '关闭导出'} onClick={close} className={iconButton}>
            <X className="h-4 w-4" />
          </button>
        </div>
        {!info && !failure && <p role="status" className="py-5 text-center text-[#C2C2C2]">正在核对导出范围…</p>}
        {info && <Summary info={info} request={request} />}
        {info?.total === 0 && <p role="status">已没有符合条件的收藏，请返回列表查看。</p>}
        {info?.total > 0 && (
          <>
            <p className="text-sm leading-relaxed text-[#D4D4D4]">
              导出所有匹配的收藏，默认只含文件名、片段位置和时间。
            </p>
            <fieldset disabled={Boolean(format)} className="space-y-3">
              <label className="flex items-center gap-2">
                <input type="checkbox" checked={includeContent} className="h-4 w-4 accent-white"
                  onChange={(e) => { setContent(e.target.checked); setStarted(false) }} />
                附上原文片段
              </label>
              {info.note_count > 0 && (
                <label className="flex items-center gap-2">
                  <input type="checkbox" checked={includeNotes} className="h-4 w-4 accent-white"
                    onChange={(e) => { setNotes(e.target.checked); setStarted(false) }} />
                  附上私人备注
                </label>
              )}
            </fieldset>
            <p className="text-xs leading-relaxed text-balance text-[#B4B4B4]">导出不调用模型。文件未加密，请妥善保管。</p>
          </>
        )}
        {failure && <p role="alert" className="text-amber-200">{failure}</p>}
        {started && <p role="status" className="text-xs text-[#C6C6C6]">已请求下载，请查看浏览器下载记录。</p>}
        {failure && !info && <button type="button" className="underline" onClick={checkAgain}>重新核对</button>}
        {info?.total > 0 && (
          <div className="flex flex-wrap gap-2">
            {['txt', 'json'].map((kind) => (
              <button type="button" key={kind} disabled={Boolean(format)} onClick={() => download(kind)}
                className={`${primary} flex-1 whitespace-nowrap px-3`}>
                {format === kind ? <Loader2 className="h-4 w-4 animate-spin" /> : <Download className="h-4 w-4" />}
                下载 {kind.toUpperCase()}
              </button>
            ))}
          </div>
        )}
      </div>
    </Modal>
  )
}
