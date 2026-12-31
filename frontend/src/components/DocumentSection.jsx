import { ChevronRight, FileText, Loader2, RefreshCw, Trash2, X } from 'lucide-react'
import { UploadButton } from './LibraryControls'
import { LIBRARY_PAGE_SIZE } from '../api/documents'

const iconButton = 'shrink-0 rounded-md p-1.5 text-[#B4B4B4] hover:bg-[#383838] hover:text-white disabled:opacity-50'
const jobText = {
  uploading: '正在上传和处理',
  waiting: '相同文档正在处理，将自动更新',
  processing: '正在建立索引，将自动更新',
  queued: '等待上传',
}

export function UploadItem({ job, queue }) {
  const busy = ['uploading', 'waiting', 'processing'].includes(job.state)
  const label = job.upgradeId && (busy || job.state === 'queued')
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
        {busy ? <Loader2 className="mt-0.5 h-3.5 w-3.5 shrink-0 animate-spin" /> : (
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
      {busy && <button type="button" className="mt-1 underline underline-offset-2" onClick={() => queue.pause(job.id)}>停止等待</button>}
      {error && job.canRetry && (
        <button type="button" className="mt-1 underline underline-offset-2" onClick={() => queue.retry(job.id)}>
          {job.resumable ? '继续查询' : job.keywordOnly ? '重新导入' : '重新上传'}
        </button>
      )}
    </div>
  )
}

export default function DocumentSection({ library, backendInfo }) {
  const { documents, jobs, queue, confirmRemoval, refresh, refreshing, error } = library
  return (
    <section className="flex max-h-[40%] min-h-0 flex-col border-t border-[#2E2E2E] px-3 py-3">
      <div className="mb-1.5 flex items-center justify-between">
        <button
          type="button" title="打开资料库" onClick={() => library.open()}
          className="flex items-center gap-0.5 rounded-md py-1 text-xs font-medium text-[#B4B4B4] hover:text-white"
        >
          <span>文档资料（{library.total}）</span><ChevronRight className="h-3.5 w-3.5" />
        </button>
        <div className="flex items-center gap-0.5">
          <button type="button" title="刷新文档列表" disabled={refreshing} onClick={refresh} className={iconButton}>
            <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? 'animate-spin' : ''}`} />
          </button>
          <UploadButton library={library} className="flex items-center gap-1.5 rounded-lg px-2 py-1.5 text-xs text-[#ECECEC] hover:bg-[#383838]" />
        </div>
      </div>
      <div className="min-h-0 overflow-y-auto">
        {library.keywordOnly && (
          <p className="mb-2 px-1.5 text-xs leading-relaxed text-[#B4B4B4]">
            {backendInfo.embeddingConfigured ? '当前仅按关键词导入，可在资料库切换。' : '未配置向量服务，可导入资料并按关键词查找。'}
          </p>
        )}
        {error && <p role="alert" className="mb-1.5 text-xs text-rose-300">{error}</p>}
        {!library.panel && jobs.filter((job) => job.state !== 'done').map((job) => <UploadItem key={job.id} job={job} queue={queue} />)}
        {!documents.length && !jobs.length && (
          <p className="py-1 text-xs leading-relaxed text-[#9B9B9B]">可多选 {library.formats.label}，单个文件不超过 10 MB。</p>
        )}
        {documents.slice(0, LIBRARY_PAGE_SIZE).map((doc) => (
          <div key={doc.id} className="group flex items-center gap-1.5 rounded-lg py-0.5 pl-1.5 text-xs text-[#D4D4D4] hover:bg-[#242424]">
            <button type="button" onClick={() => library.open(doc.id)} className="flex min-w-0 flex-1 items-center gap-1.5 py-1.5 text-left">
              <FileText className="h-3.5 w-3.5 shrink-0 text-[#9B9B9B]" />
              <span className="truncate" title={doc.filename}>{doc.filename}</span>
            </button>
            <button type="button" onClick={() => confirmRemoval(doc)} title="删除文档" className={`${iconButton} hover:text-rose-300 md:opacity-0 md:group-hover:opacity-100 md:focus-visible:opacity-100`}>
              <Trash2 className="h-3.5 w-3.5" />
            </button>
          </div>
        ))}
        {library.total > LIBRARY_PAGE_SIZE && (
          <button type="button" onClick={() => library.open()}
            className="mt-1 flex w-full items-center justify-center gap-1 rounded-lg p-2 text-xs text-[#D4D4D4] hover:bg-white/10">
            查看全部 {library.total} 份资料<ChevronRight className="h-3.5 w-3.5" />
          </button>
        )}
      </div>
    </section>
  )
}
