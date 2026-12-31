import { pdfSuffix } from '../pdfPages'
import { useState } from 'react'
import { externalUrl } from '../externalLinks'
import { sourceMatch } from '../documentScope'
import CopyButton from './CopyButton'
import {
  BookOpen,
  ChevronDown,
  ChevronRight,
  ExternalLink,
  Globe,
} from 'lucide-react'

/** 暗色可展开的知识库片段与网页参考来源卡片 */
export default function SourcesCard({ sources, onRead }) {
  const [open, setOpen] = useState(false)
  if (!sources || sources.length === 0) return null

  const docCount = sources.filter((s) => s.type !== 'web').length
  const webCount = sources.filter((s) => s.type === 'web').length
  let label = `参考了 ${docCount} 处文档片段`
  if (sources[0]?.match_mode === 'overview') {
    label = sources.some((s) => s.sampled)
      ? `抽取了 ${docCount} 个片段，未覆盖全文` : `已提供全部 ${docCount} 个原文片段`
  } else if (sources[0]?.match_mode === 'passages') {
    label = `已提供 ${docCount} 个手动选段`
  } else if (sources[0]?.match_mode === 'chunk') {
    label = '已提供指定原文片段'
  } else if (webCount > 0) {
    label = docCount > 0
      ? `参考了 ${docCount} 处文档片段与 ${webCount} 个网页`
      : `参考了 ${webCount} 个网页来源`
  }

  return (
    <div className="mb-3 rounded-xl border border-[#303030] bg-[#1B1B1B] text-xs">
      <button
        type="button"
        aria-expanded={open} onClick={() => setOpen((prev) => !prev)}
        className="flex w-full items-center justify-between px-3.5 py-2.5 text-left text-[#D4D4D4] transition-colors hover:text-white"
      >
        <span className="flex items-center gap-2 font-medium">
          {webCount > 0 && docCount === 0 ? (
            <Globe className="h-3.5 w-3.5 text-[#9B9B9B]" />
          ) : (
            <BookOpen className="h-3.5 w-3.5 text-[#9B9B9B]" />
          )}
          <span>{label}</span>
        </span>
        {open ? (
          <ChevronDown className="h-3.5 w-3.5 text-[#9B9B9B]" />
        ) : (
          <ChevronRight className="h-3.5 w-3.5 text-[#9B9B9B]" />
        )}
      </button>

      {open && (
        <div className="space-y-2 border-t border-[#2E2E2E] p-3">
          {sources.map((src, idx) => {
            if (src.type === 'web') {
              const safeUrl = externalUrl(src.url)?.href
              return (
                <div
                  key={`web-${src.url || idx}-${idx}`}
                  className="rounded-lg bg-[#242424] p-3"
                >
                  <div className="mb-1 flex items-center justify-between gap-2">
                    {safeUrl ? (
                      <a
                        href={safeUrl}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="flex min-w-0 items-center gap-1.5 font-medium text-[#7AB7FF] hover:underline"
                      >
                        <Globe className="h-3.5 w-3.5 shrink-0" />
                        <span className="truncate">{src.title || safeUrl}</span>
                        <ExternalLink className="h-3 w-3 shrink-0" />
                      </a>
                    ) : (
                      <span className="truncate font-medium text-[#ECECEC]">
                        {src.title}
                      </span>
                    )}
                    <span className="shrink-0 text-[#9B9B9B]">网页</span>
                  </div>
                  {src.content && (
                    <p className="line-clamp-3 leading-relaxed text-[#B4B4B4]">
                      {src.content}
                    </p>
                  )}
                </div>
              )
            }

            return (
              <div
                key={`doc-${src.doc_id}-${src.chunk_index}-${idx}`}
                className="rounded-lg bg-[#242424] p-3"
              >
                <div className="mb-1 flex flex-wrap items-center justify-between gap-2 text-[#9B9B9B]">
                  <span className="break-all font-medium text-[#ECECEC]">
                    {src.match_mode === 'passages' && `选段 ${idx + 1} · `}{src.filename}（片段 {src.chunk_index}）{pdfSuffix(src)}
                  </span>
                  <span>
                    {sourceMatch(src)}
                  </span>
                </div>
                <p className="line-clamp-4 whitespace-pre-wrap leading-relaxed text-[#B4B4B4]">
                  {src.content}
                </p>
                <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
                  {src.doc_id && (
                    <button type="button" onClick={() => onRead(src.doc_id, src.chunk_index)}
                      className="inline-flex items-center gap-1 text-[#D4D4D4] hover:text-white">
                      查看上下文 <ChevronRight className="h-3.5 w-3.5" />
                    </button>
                  )}
                  {src.content && <CopyButton label="复制引用" text={`${src.filename}（片段 ${src.chunk_index}）${pdfSuffix(src)}\n${src.content}`} />}
                </div>
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}
