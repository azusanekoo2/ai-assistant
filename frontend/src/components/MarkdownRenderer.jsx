import { isValidElement, memo } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import rehypeHighlight from 'rehype-highlight'
import 'highlight.js/styles/github-dark.css'
import CopyButton from './CopyButton'
import { externalUrl } from '../externalLinks'
import ExternalImage from './ExternalImage'

function containsImage(node) {
  return node?.tagName === 'img' || Boolean(node?.children?.some(containsImage))
}

function MarkdownLink({ node, href, children }) {
  const link = externalUrl(href)
  if (!link) return <>{children}</>
  const linkedImage = containsImage(node)
  // 图片自己有加载按钮。将包裹它的超链接放在旁边，避免按钮触发导航。
  return (
    <>
      {linkedImage && children}
      <a
        href={link.href} target="_blank" rel="noopener noreferrer"
        className={`${linkedImage ? 'ml-1 inline-block max-w-full break-all text-xs' : ''} font-medium text-[#7AB7FF] underline decoration-[#7AB7FF]/40 underline-offset-3 transition-colors hover:decoration-[#7AB7FF]`}
      >
        {linkedImage ? ` 查看链接 · ${link.host}` : children}
      </a>
    </>
  )
}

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

/** ChatGPT 暗色风格代码块（#1B1E26 主体 + #252A34 顶栏，与 #212121 画布无缝融合） */
function CodeBlock({ children }) {
  const codeEl = Array.isArray(children) ? children[0] : children
  const className = isValidElement(codeEl) ? codeEl.props?.className || '' : ''
  const langMatch = /language-([a-zA-Z0-9_+-]+)/.exec(className)
  const language = langMatch ? langMatch[1] : 'code'
  const rawCode = extractPlainText(codeEl).replace(/\n$/, '')

  return (
    <div className="my-3.5 overflow-hidden rounded-xl border border-[#303642] bg-[#1B1E26] text-[#E6EDF3]">
      <div className="flex items-center justify-between border-b border-[#303642] bg-[#252A34] px-3.5 py-2 text-xs text-[#9CA7B8]">
        <span className="font-mono lowercase">{language}</span>
        <CopyButton text={rawCode} label="复制代码" />
      </div>
      <pre className="overflow-x-auto p-4 text-sm leading-6">{children}</pre>
    </div>
  )
}

/** 暗色 ChatGPT 风格 Markdown 正文渲染器 */
function MarkdownRenderer({ content }) {
  return (
    <div className="markdown-body text-[15px] leading-[1.75] text-[#ECECEC] break-words">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        rehypePlugins={[rehypeHighlight]}
        components={{
          pre: ({ children }) => <CodeBlock>{children}</CodeBlock>,
          code: ({ node, className, children, ...props }) => {
            const isBlock =
              Boolean(className && className.includes('hljs')) ||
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
                className="rounded-md bg-[#2F2F2F] px-1.5 py-0.5 font-mono text-sm text-[#ECECEC]"
                {...props}
              >
                {children}
              </code>
            )
          },
          a: MarkdownLink,
          img: ExternalImage,
          table: ({ children }) => (
            <div className="my-3.5 overflow-x-auto rounded-lg border border-[#343434]">
              <table className="w-full border-collapse text-left text-sm">
                {children}
              </table>
            </div>
          ),
          thead: ({ children }) => (
            <thead className="bg-[#2A2A2A] text-[#ECECEC]">{children}</thead>
          ),
          th: ({ children }) => (
            <th className="border-b border-[#343434] px-3.5 py-2.5 text-xs font-semibold">
              {children}
            </th>
          ),
          td: ({ children }) => (
            <td className="border-b border-[#2B2B2B] px-3.5 py-2.5 align-top text-sm text-[#DCDCDC]">
              {children}
            </td>
          ),
          blockquote: ({ children }) => (
            <blockquote className="my-3.5 border-l-2 border-[#525252] pl-4 text-[#B4B4B4]">
              {children}
            </blockquote>
          ),
          h1: ({ children }) => (
            <h1 className="mt-5 mb-2.5 text-[22px] font-semibold tracking-tight text-white">
              {children}
            </h1>
          ),
          h2: ({ children }) => (
            <h2 className="mt-4 mb-2 text-base font-semibold tracking-tight text-white">
              {children}
            </h2>
          ),
          h3: ({ children }) => (
            <h3 className="mt-3.5 mb-1.5 text-[15px] font-semibold text-white">
              {children}
            </h3>
          ),
          p: ({ children }) => (
            <p className="my-2.5 first:mt-0 last:mb-0">{children}</p>
          ),
          ul: ({ children }) => (
            <ul className="my-2.5 list-disc space-y-1.5 pl-5">{children}</ul>
          ),
          ol: ({ children }) => (
            <ol className="my-2.5 list-decimal space-y-1.5 pl-5">{children}</ol>
          ),
          li: ({ children }) => <li className="leading-[1.75]">{children}</li>,
          hr: () => <hr className="my-5 border-[#343434]" />,
        }}
      >
        {content}
      </ReactMarkdown>
    </div>
  )
}

export default memo(MarkdownRenderer)
