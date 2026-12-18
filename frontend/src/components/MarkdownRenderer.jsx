import { isValidElement, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import rehypeHighlight from 'rehype-highlight'
import 'highlight.js/styles/github-dark.css'
import { Check, Copy } from 'lucide-react'

/** 递归提取 rehype-highlight 拆分后的代码纯文本，确保一键复制准确无乱码 */
function extractPlainText(node) {
  if (typeof node === 'string' || typeof node === 'number') {
    return String(node)
  }
  if (Array.isArray(node)) {
    return node.map(extractPlainText).join('')
  }
  if (isValidElement(node) && node.props?.children) {
    return extractPlainText(node.props.children)
  }
  return ''
}

/** 带语言标签与一键复制按钮的深色代码块 */
function CodeBlock({ children }) {
  const [copied, setCopied] = useState(false)

  const codeEl = Array.isArray(children) ? children[0] : children
  const className = isValidElement(codeEl) ? codeEl.props?.className || '' : ''
  const langMatch = /language-([a-zA-Z0-9_+-]+)/.exec(className)
  const language = langMatch ? langMatch[1] : 'code'
  const rawCode = extractPlainText(codeEl).replace(/\n$/, '')

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(rawCode)
      setCopied(true)
      setTimeout(() => setCopied(false), 1800)
    } catch {
      // 兜底兼容非 HTTPS 剪贴板环境
      const area = document.createElement('textarea')
      area.value = rawCode
      document.body.appendChild(area)
      area.select()
      document.execCommand('copy')
      document.body.removeChild(area)
      setCopied(true)
      setTimeout(() => setCopied(false), 1800)
    }
  }

  return (
    <div className="my-3 overflow-hidden rounded-xl border border-[#2C2D33] bg-[#16181D] text-[#E6EAF2]">
      <div className="flex items-center justify-between border-b border-[#262830] bg-[#1D2027] px-3 py-1.5 text-[11px] text-[#9AA2B1]">
        <span className="font-mono lowercase">{language}</span>
        <button
          type="button"
          onClick={handleCopy}
          className="flex items-center gap-1 rounded-md px-2 py-0.5 text-[11px] text-[#CBD5E1] transition hover:bg-white/10 hover:text-white"
        >
          {copied ? (
            <>
              <Check className="h-3 w-3 text-emerald-400" />
              <span className="text-emerald-400">已复制</span>
            </>
          ) : (
            <>
              <Copy className="h-3 w-3" />
              <span>复制代码</span>
            </>
          )}
        </button>
      </div>
      <pre className="overflow-x-auto p-3.5 text-[13px] leading-6">
        {children}
      </pre>
    </div>
  )
}

/** 阶段 5：面向 AI 助手回复的 Markdown 完整渲染器（支持 GFM 表格与语法高亮） */
export default function MarkdownRenderer({ content }) {
  return (
    <div className="markdown-body text-sm leading-7 text-[#1C1B18] break-words">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        rehypePlugins={[rehypeHighlight]}
        components={{
          pre: ({ children }) => <CodeBlock>{children}</CodeBlock>,
          code: ({ className, children, ...props }) => {
            const isBlock = Boolean(className && className.includes('hljs')) ||
              Boolean(className && className.includes('language-'))
            if (isBlock) {
              return (
                <code className={`${className || ''} font-mono`} {...props}>
                  {children}
                </code>
              )
            }
            return (
              <code
                className="rounded-md border border-[#E7E4DC] bg-[#F5F3EE] px-1.5 py-0.5 font-mono text-[12.5px] text-[#2D2A24]"
                {...props}
              >
                {children}
              </code>
            )
          },
          a: ({ href, children }) => {
            const safeHref =
              href && /^https?:\/\//i.test(href) ? href : undefined
            return (
              <a
                href={safeHref}
                target="_blank"
                rel="noopener noreferrer"
                className="font-medium text-[#2563EB] underline decoration-[#2563EB]/40 underline-offset-2 transition hover:decoration-[#2563EB]"
              >
                {children}
              </a>
            )
          },
          table: ({ children }) => (
            <div className="my-3 overflow-x-auto rounded-lg border border-[#E7E4DC]">
              <table className="w-full border-collapse text-left text-xs">
                {children}
              </table>
            </div>
          ),
          thead: ({ children }) => (
            <thead className="bg-[#F5F3EE] text-[#44413A]">{children}</thead>
          ),
          th: ({ children }) => (
            <th className="border-b border-[#E7E4DC] px-3 py-2 font-semibold">
              {children}
            </th>
          ),
          td: ({ children }) => (
            <td className="border-b border-[#EFECE4] px-3 py-2 align-top">
              {children}
            </td>
          ),
          blockquote: ({ children }) => (
            <blockquote className="my-3 border-l-3 border-[#CFCAC0] bg-[#FAF9F6] py-1.5 pl-3.5 pr-2 text-[#57534A]">
              {children}
            </blockquote>
          ),
          h1: ({ children }) => (
            <h1 className="mt-4 mb-2 text-lg font-semibold tracking-tight text-[#1C1B18]">
              {children}
            </h1>
          ),
          h2: ({ children }) => (
            <h2 className="mt-4 mb-2 text-base font-semibold tracking-tight text-[#1C1B18]">
              {children}
            </h2>
          ),
          h3: ({ children }) => (
            <h3 className="mt-3 mb-1.5 text-sm font-semibold text-[#1C1B18]">
              {children}
            </h3>
          ),
          p: ({ children }) => <p className="my-2 first:mt-0 last:mb-0">{children}</p>,
          ul: ({ children }) => (
            <ul className="my-2 list-disc space-y-1 pl-5">{children}</ul>
          ),
          ol: ({ children }) => (
            <ol className="my-2 list-decimal space-y-1 pl-5">{children}</ol>
          ),
          li: ({ children }) => <li className="leading-7">{children}</li>,
          hr: () => <hr className="my-4 border-[#E7E4DC]" />,
        }}
      >
        {content}
      </ReactMarkdown>
    </div>
  )
}
