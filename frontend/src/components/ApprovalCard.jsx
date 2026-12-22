import { useEffect, useState } from 'react'
import { Check, ShieldAlert, X } from 'lucide-react'

function formatToolName(name) {
  if (name?.startsWith('mcp_')) {
    return name.replace(/^mcp_/, 'MCP · ').replace('__', ' / ')
  }
  return name || '外部工具'
}

/** 网页端 Human-in-the-Loop 工具审批卡片（支持倒计时与批准/拒绝） */
export default function ApprovalCard({ approval, onResolve }) {
  const [remaining, setRemaining] = useState(approval?.timeout_sec || 60)
  const [submitting, setSubmitting] = useState(false)

  useEffect(() => {
    if (!approval || approval.status !== 'pending') return undefined
    setRemaining(approval.timeout_sec || 60)
    const start = Date.now()
    const totalMs = (approval.timeout_sec || 60) * 1000
    const timer = setInterval(() => {
      const left = Math.max(0, Math.ceil((totalMs - (Date.now() - start)) / 1000))
      setRemaining(left)
    }, 500)
    return () => clearInterval(timer)
  }, [approval?.approval_id, approval?.status, approval?.timeout_sec])

  if (!approval) return null

  const handleClick = async (approved) => {
    if (submitting || approval.status !== 'pending') return
    setSubmitting(true)
    try {
      await onResolve?.(approval.approval_id, approved)
    } finally {
      setSubmitting(false)
    }
  }

  const isPending = approval.status === 'pending'

  return (
    <div className="mb-3 rounded-2xl border border-[#3A3A3A] bg-[#1B1E26] p-3.5 text-sm text-[#ECECEC]">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2 font-medium">
          <ShieldAlert className="h-4 w-4 shrink-0 text-[#ECECEC]" />
          <span>请求调用工具：{formatToolName(approval.tool_name)}</span>
        </div>
        {isPending ? (
          <span className="text-xs text-[#9B9B9B] tabular-nums">
            剩余 {remaining}s
          </span>
        ) : (
          <span className="text-xs text-[#9B9B9B]">
            {approval.approved ? '已允许执行' : '已拒绝执行'}
          </span>
        )}
      </div>

      {approval.args_preview && (
        <pre className="mt-2 overflow-x-auto rounded-lg border border-[#303642] bg-[#252A34] px-3 py-2 font-mono text-xs text-[#D4D4D4]">
          {approval.args_preview}
        </pre>
      )}

      {isPending && (
        <div className="mt-3 flex items-center gap-2">
          <button
            type="button"
            disabled={submitting}
            onClick={() => handleClick(true)}
            className="inline-flex items-center gap-1.5 rounded-lg bg-white px-3 py-1.5 text-xs font-medium text-[#171717] transition-colors hover:bg-[#D4D4D4] disabled:bg-[#424242] disabled:text-[#212121]"
          >
            <Check className="h-3.5 w-3.5" />
            允许执行
          </button>
          <button
            type="button"
            disabled={submitting}
            onClick={() => handleClick(false)}
            className="inline-flex items-center gap-1.5 rounded-lg border border-[#3A3A3A] bg-[#2F2F2F] px-3 py-1.5 text-xs font-medium text-[#ECECEC] transition-colors hover:bg-[#383838] disabled:opacity-50"
          >
            <X className="h-3.5 w-3.5" />
            拒绝
          </button>
        </div>
      )}
    </div>
  )
}
