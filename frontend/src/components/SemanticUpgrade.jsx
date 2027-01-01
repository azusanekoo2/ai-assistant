import { useState } from 'react'
import { Loader2, ScanText } from 'lucide-react'
import { Modal, primary } from './LibraryControls'

export default function SemanticUpgrade({ doc, plan, library, refresh }) {
  const replace = plan.replace_existing === true
  const action = replace ? '重建语义索引' : '启用语义检索'
  const [confirming, setConfirming] = useState(null)
  const job = library.jobs.findLast((j) => j.upgradeId === doc.id && !j.docId)
  if (job && (job.state !== 'error' || job.resumable)) {
    return (
      <div role="status" className="mt-2 flex flex-wrap items-center gap-1.5 text-xs text-[#B4B4B4]">
        {job.state === 'error' ? (
          <button type="button" className="underline" onClick={() => library.queue.retry(job.id)}>继续查询语义索引进度</button>
        ) : (
          <>
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
            {job.held ? '已暂停提交语义索引，可在任务列表继续' : job.state === 'queued' ? '语义索引排队中' : '正在建立语义索引'}
            {job.total > 1 && <span className="tabular-nums">{job.completed} / {job.total}</span>}
          </>
        )}
      </div>
    )
  }
  return (
    <div className="mt-2 text-xs">
      <button type="button" className="inline-flex items-center gap-1.5 rounded-md py-1 text-[#D4D4D4] hover:text-white hover:underline" onClick={() => setConfirming(plan)}>
        <ScanText className="h-3.5 w-3.5" />{action}
      </button>
      {job?.message && <span className="ml-1.5 text-rose-200">
        {job.message}
        <button type="button" className="ml-1.5 underline" onClick={() => {
          library.queue.dismiss(job.id)
          refresh()
        }}>重新核对</button>
      </span>}
      {confirming && (
        <Modal className="w-[408px] max-w-[92vw] rounded-2xl" titleId="upgrade-title" onClose={() => setConfirming(null)}>
          <div className="max-h-[85dvh] space-y-4 overflow-y-auto p-5 text-sm leading-relaxed">
            <h2 id="upgrade-title" className="text-[22px] font-semibold">{action}？</h2>
            <div className="space-y-2 rounded-xl bg-[#2B2B2B] p-3.5 text-[#ECECEC]">
              <p className="break-all font-medium">{doc.filename}</p>
              {replace && <p className="break-all text-xs text-[#B4B4B4]">原模型　{confirming.previous_model || '来源未知'}</p>}
              <p className="break-all text-xs text-[#B4B4B4]">{replace ? '目标模型' : '向量模型'}　{confirming.model}</p>
              <p className="text-xs text-[#B4B4B4]">共 {confirming.chunk_count} 个片段，预计分 {confirming.batches} 批提交</p>
            </div>
            <p className="text-[#D4D4D4]">
              将把这些原文片段发送给向量服务，服务商可能收费。完成后可按语义和关键词查找，已有引用保持有效。
            </p>
            {replace && <p className="text-sm leading-relaxed text-amber-200">
              成功后将替换旧向量，无法直接撤销。文件名、片段编号和资料组会保留。
              {confirming.previous_model === confirming.model && '模型同名，服务地址、版本或已记录的来源可能不同。'}
            </p>}
            <p className="text-xs text-[#B4B4B4]">
              {replace ? '失败时保留原索引。' : '失败时保留关键词资料。'}重试可能产生额外费用。
            </p>
            <div className="flex justify-end gap-2">
              <button type="button" onClick={() => setConfirming(null)} className="rounded-full px-4 py-2 hover:bg-[#383838]">取消</button>
              <button type="button" className={primary} onClick={() => {
                library.queue.enableSemantic(doc, confirming)
                setConfirming(null)
              }}>{replace ? '确认替换' : '确认启用'}</button>
            </div>
          </div>
        </Modal>
      )}
    </div>
  )
}
