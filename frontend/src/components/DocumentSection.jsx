import { ChevronRight, FileText, RefreshCw, Trash2 } from 'lucide-react'
import UploadJobs from './UploadJobs'
import { UploadButton } from './LibraryControls'
import { LIBRARY_PAGE_SIZE } from '../api/documents'

const iconButton = 'shrink-0 rounded-md p-1.5 text-[#B4B4B4] hover:bg-[#383838] hover:text-white disabled:opacity-50'

export default function DocumentSection({ library, backendInfo }) {
  const { documents, jobs, confirmRemoval, refresh, refreshing, error } = library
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
        {!library.panel && <UploadJobs library={library} onOpen={library.open} />}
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
