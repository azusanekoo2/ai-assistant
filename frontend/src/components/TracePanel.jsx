import { useState } from 'react'
import { ChevronDown, ChevronRight, Clock, Cpu, Wrench } from 'lucide-react'

function formatDuration(ms) {
  const sec = Number(ms || 0) / 1000
  return sec >= 10 ? `${sec.toFixed(1)}s` : `${sec.toFixed(2)}s`
}

function formatToolLabel(name) {
  if (name === 'web_search') return '联网搜索'
  if (name === 'fetch_webpage') return '读取网页'
  if (name === 'search_documents') return '检索知识库'
  if (name === 'list_documents') return '查看文档目录'
  if (name?.startsWith('mcp_')) return name.replace(/^mcp_/, 'MCP · ').replace('__', ' / ')
  return name || '工具调用'
}

/** 扁平克制的折叠式 Agent 执行轨迹面板（严格遵循 DESIGN.md 暗色层次） */
export default function TracePanel({ trace, streaming }) {
  const [open, setOpen] = useState(false)
  if (!trace || !Array.isArray(trace.steps) || trace.steps.length === 0) {
    return null
  }

  const cachePct = Math.round((trace.cache_hit_rate || 0) * 100)
  const cost = Number(trace.cost_cny || 0)
  const periodLabel = trace.pricing_period === 'peak' ? '峰' : '谷'
  const toolCount = Number(trace.tool_count || 0)

  return (
    <div className="mb-2.5">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="inline-flex max-w-full items-center gap-1.5 rounded-lg px-2 py-1 text-xs text-[#9B9B9B] transition-colors hover:bg-[#2F2F2F] hover:text-[#ECECEC]"
      >
        {open ? (
          <ChevronDown className="h-3.5 w-3.5 shrink-0" />
        ) : (
          <ChevronRight className="h-3.5 w-3.5 shrink-0" />
        )}
        <span className="truncate tabular-nums">
          {streaming ? '执行中' : '执行轨迹'}
          {' · '}
          {trace.model}
          {toolCount > 0 ? ` · ${toolCount} 次工具` : ''}
          {' · '}
          {formatDuration(trace.total_latency_ms)}
          {trace.prompt_tokens > 0 ? ` · 缓存 ${cachePct}%` : ''}
          {cost > 0 ? ` · 约 ¥${cost.toFixed(4)}(${periodLabel})` : ''}
        </span>
      </button>

      {open && (
        <div className="mt-1.5 rounded-xl border border-[#303642] bg-[#1B1E26] px-3.5 py-2.5 text-xs text-[#C8CDD6]">
          <div className="flex flex-col gap-1.5">
            {trace.steps.map((step, idx) => {
              if (step.kind === 'llm') {
                return (
                  <div
                    key={`llm-${idx}`}
                    className="flex flex-wrap items-center justify-between gap-2 border-b border-[#252A34] pb-1.5 last:border-b-0 last:pb-0"
                  >
                    <div className="flex items-center gap-2 text-[#ECECEC]">
                      <Cpu className="h-3.5 w-3.5 shrink-0 text-[#9B9B9B]" />
                      <span>
                        第 {step.round} 轮推理（{step.model}）
                      </span>
                      {step.tools?.length > 0 && (
                        <span className="text-[#9B9B9B]">
                          → {step.tools.map(formatToolLabel).join('、')}
                        </span>
                      )}
                    </div>
                    <div className="flex items-center gap-2 text-[#9B9B9B] tabular-nums">
                      <span>{formatDuration(step.latency_ms)}</span>
                      <span>
                        {step.prompt_tokens}+{step.completion_tokens} tok
                      </span>
                    </div>
                  </div>
                )
              }

              const badge =
                step.status === 'denied'
                  ? '已拒绝'
                  : step.status === 'error'
                    ? '失败'
                    : step.approval === 'approved'
                      ? '已批准'
                      : '完成'

              return (
                <div
                  key={`tool-${idx}`}
                  className="flex flex-wrap items-center justify-between gap-2 border-b border-[#252A34] pb-1.5 last:border-b-0 last:pb-0"
                >
                  <div className="flex min-w-0 items-center gap-2">
                    <Wrench className="h-3.5 w-3.5 shrink-0 text-[#9B9B9B]" />
                    <span className="font-medium text-[#ECECEC]">
                      {formatToolLabel(step.name)}
                    </span>
                    {step.detail && (
                      <span className="truncate text-[#9B9B9B]">
                        {step.detail}
                      </span>
                    )}
                    <span className="rounded bg-[#252A34] px-1.5 py-0.5 text-[12px] text-[#B4B4B4]">
                      {badge}
                    </span>
                  </div>
                  <div className="flex items-center gap-1.5 text-[#9B9B9B] tabular-nums">
                    <Clock className="h-3 w-3" />
                    <span>{formatDuration(step.latency_ms)}</span>
                  </div>
                </div>
              )
            })}
          </div>
        </div>
      )}
    </div>
  )
}
