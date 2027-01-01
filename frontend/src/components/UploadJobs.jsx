import { useState } from 'react'
import { ChevronLeft, ChevronRight, Loader2, X } from 'lucide-react'

const PER_PAGE = 4
const link = 'py-1 underline underline-offset-2 hover:text-white'
const jobText = {
  uploading: '正在上传和处理',
  waiting: '相同文档正在处理，将自动更新',
  processing: '正在建立索引，将自动更新',
  queued: '等待上传',
}

function UploadItem({ job, queue, onOpen }) {
  const busy = ['uploading', 'waiting', 'processing'].includes(job.state)
  const pendingReceipt = job.state === 'queued' && job.resumable
  const label = job.held ? (job.upgradeId ? '已暂停提交语义索引' : '已暂停提交')
    : pendingReceipt ? '服务端已受理，等待查询进度'
    : job.upgradeId && (busy || job.state === 'queued')
    ? (job.state === 'queued' ? '语义索引排队中' : '正在建立语义索引')
    : job.keywordOnly && job.state === 'uploading' ? '正在导入原文' : jobText[job.state] || job.message
  const error = job.state === 'error'
  return (
    <div className={`mb-1.5 rounded-xl px-2.5 py-2 text-xs ${error ? 'bg-rose-500/10 text-rose-200' : 'bg-[#272727] text-[#D4D4D4]'}`}>
      <div className="flex items-start justify-between gap-1">
        <div role={error ? 'alert' : 'status'} className="min-w-0 leading-relaxed">
          <p className="truncate font-medium text-[#ECECEC]" title={job.name}>{job.name}</p>
          <p className="line-clamp-3 break-all" title={job.message}>{label}</p>
        </div>
        {busy || pendingReceipt ? <Loader2 className="mt-0.5 h-3.5 w-3.5 shrink-0 animate-spin" /> : (
          <button type="button" onClick={() => queue.dismiss(job.id)} title={job.state === 'queued' ? '取消排队' : '关闭提示'} className="rounded p-0.5 hover:bg-white/10">
            <X className="h-3.5 w-3.5" />
          </button>
        )}
      </div>
      {busy && job.total > 1 && (
        <div className="mt-1.5 text-xs text-[#B4B4B4]">
          <progress aria-label="向量化进度" value={job.completed} max={job.total} className="block h-1 w-full accent-white" />
          <span className="mt-1 block tabular-nums">{job.completed} / {job.total} 个片段</span>
        </div>
      )}
      {(busy || pendingReceipt) && <button type="button" className={link} onClick={() => queue.pause(job.id)}>停止等待</button>}
      {job.state === 'reused' && job.docId && (
        <button type="button" className={link} onClick={() => onOpen(job.docId)}>查看已复用资料</button>
      )}
      {error && job.canRetry && (
        <button type="button" className={link} onClick={() => queue.retry(job.id)}>
          {job.resumable ? '继续查询' : job.keywordOnly ? '重新导入' : '重新上传'}
        </button>
      )}
    </div>
  )
}

function SubmissionControls({ queue, waiting }) {
  const [confirm, setConfirm] = useState(null)
  const held = waiting.filter((j) => j.held)
  if (!held.length) {
    return <button type="button" className={link} onClick={queue.holdSubmissions}>暂停后续提交</button>
  }
  // 确认期间新加入的任务仍保持暂停；已经单独取消的条目从目标中移除。
  const ids = confirm ? held.filter((j) => confirm.has(j.id)).map((j) => j.id) : []
  if (ids.length) {
    return (
      <div className="w-full">
        <p role="status">取消这 {ids.length} 项待提交任务？已提交的任务会继续。{ids.length < held.length && '新加入的任务仍暂停。'}</p>
        <div className="flex flex-wrap gap-x-3">
          <button type="button" className={`${link} text-rose-200`} onClick={() => {
            queue.cancelHeld(ids)
            setConfirm(null)
          }}>确认取消 {ids.length} 项</button>
          <button type="button" className={link} onClick={() => setConfirm(null)}>保持暂停</button>
        </div>
      </div>
    )
  }
  return (
    <div className="w-full">
      <p role="status">已暂停后续提交。已受理的任务继续处理，新加入的任务也将暂停。</p>
      <div className="flex flex-wrap gap-x-3">
        <button type="button" className={link} onClick={queue.resumeSubmissions}>继续提交</button>
        <button type="button" className={link} onClick={() => setConfirm(new Set(held.map((j) => j.id)))}>取消待提交任务</button>
      </div>
    </div>
  )
}

function TaskList({ pending, queue, onOpen, done }) {
  const [offset, setOffset] = useState(0)
  const [errorsOnly, setErrorsOnly] = useState(false)
  const waiting = pending.filter((j) => j.state === 'queued' && !j.resumable)
  const errors = pending.filter((j) => j.state === 'error')
  const reused = pending.filter((j) => j.state === 'reused')
  const processing = pending.length - waiting.length - errors.length - reused.length
  const summary = [
    processing && `进行中 ${processing}`, waiting.length && `待提交 ${waiting.length}`,
    done && `已完成 ${done}`, reused.length && `已复用 ${reused.length}`, errors.length && `需处理 ${errors.length}`,
  ].filter(Boolean).join(' · ')
  const showErrors = errorsOnly && errors.length > 0
  const visible = showErrors ? errors : pending
  const start = Math.min(offset, Math.floor((visible.length - 1) / PER_PAGE) * PER_PAGE)
  const end = Math.min(visible.length, start + PER_PAGE)
  return (
    <section aria-label="导入任务" className="mb-2 text-xs leading-relaxed text-[#D4D4D4]">
      {(pending.length > 1 || waiting.length > 0) && (
        <div className="mb-1 px-1.5">
          <p role="status" className="tabular-nums">{summary}</p>
          <div className="flex flex-wrap gap-x-3">
            {waiting.length > 0 && <SubmissionControls queue={queue} waiting={waiting} />}
            {(showErrors || (errors.length > 0 && pending.length > PER_PAGE)) && (
              <button type="button" className={link} onClick={() => {
                setOffset(0)
                setErrorsOnly(!showErrors)
              }}>{showErrors ? '查看全部任务' : '只看需处理'}</button>
            )}
            {reused.length > 1 && (
              <button type="button" className={link} onClick={() => queue.dismissReused(reused.map((j) => j.id))}>
                关闭复用提示
              </button>
            )}
          </div>
        </div>
      )}
      {visible.length > PER_PAGE && (
        <nav aria-label="导入任务翻页" className="flex items-center justify-between pb-1">
          <button type="button" aria-label="上一页任务" disabled={!start} className="rounded-lg p-1.5 hover:bg-white/10 disabled:opacity-40"
            onClick={() => setOffset(start - PER_PAGE)}><ChevronLeft className="h-4 w-4" /></button>
          <span className="tabular-nums">任务 {start + 1}–{end} / {visible.length}</span>
          <button type="button" aria-label="下一页任务" disabled={end >= visible.length} className="rounded-lg p-1.5 hover:bg-white/10 disabled:opacity-40"
            onClick={() => setOffset(end)}><ChevronRight className="h-4 w-4" /></button>
        </nav>
      )}
      {visible.slice(start, end).map((job) => <UploadItem key={job.id} job={job} queue={queue} onOpen={onOpen} />)}
    </section>
  )
}

export default function UploadJobs({ library: { jobs, queue }, onOpen }) {
  const pending = jobs.filter((job) => job.state !== 'done')
  if (!pending.length) return null
  return <TaskList pending={pending} queue={queue} onOpen={onOpen} done={jobs.length - pending.length} />
}
