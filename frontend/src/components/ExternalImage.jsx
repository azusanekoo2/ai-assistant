import { useState } from 'react'
import { Image as ImageIcon } from 'lucide-react'
import { externalUrl } from '../externalLinks'

/** 模型、网页和文档中的 Markdown 图片需要单独点击。授权只绑定当前消息里的确切地址。 */
export default function ExternalImage({ src, alt }) {
  const [allowed, setAllowed] = useState(null)
  const [failed, setFailed] = useState(null)
  const url = externalUrl(src)
  if (!url) return <span className="text-[#B4B4B4]">{alt || '图片地址不可用'}</span>
  const { href, host } = url
  if (allowed === href) {
    return (
      <img
        alt={alt || '外部图片'} src={href} referrerPolicy="no-referrer" decoding="async"
        className="my-2 block max-h-[60vh] max-w-full rounded-xl object-contain"
        onError={() => { setFailed(href); setAllowed(null) }}
      />
    )
  }
  return (
    <span className="my-1 inline-flex max-w-full flex-wrap items-center gap-x-2 gap-y-1 align-middle">
      {alt && <span className="break-all text-sm text-[#D4D4D4]">{alt}</span>}
      <button type="button" title={href} onClick={() => setAllowed(href)}
        className="inline-flex min-w-0 max-w-full items-center gap-1.5 rounded-xl border border-[#484848] bg-[#292929] px-2.5 py-1.5 text-left text-xs text-[#D4D4D4] hover:bg-[#363636]">
        <ImageIcon className="h-3.5 w-3.5 shrink-0" />
        <span className="break-all">{failed === href ? '图片加载失败，重试' : '加载外部图片'} · <bdi>{host}</bdi></span>
      </button>
    </span>
  )
}
