import { useEffect, useState } from 'react'
import { Check, Copy } from 'lucide-react'

async function copyText(text, source) {
  try {
    await navigator.clipboard.writeText(text)
    return true
  } catch {
    // 旧版浏览器下，放到当前对话框内，避免被原生 dialog 的 inert 机制拦截。
    if (!source.isConnected) return false
    const area = document.createElement('textarea')
    area.value = text
    area.readOnly = true
    area.className = 'fixed top-0 left-0 h-px w-px opacity-0'
    const container = source.closest('dialog') || document.body
    container.appendChild(area)
    try {
      area.select()
      return document.execCommand('copy')
    } catch {
      return false
    } finally {
      area.remove()
      source.focus({ preventScroll: true })
    }
  }
}

export default function CopyButton({ text, label, title = label, iconOnly = false }) {
  const [message, setMessage] = useState('')
  useEffect(() => {
    if (!message) return
    const timeout = setTimeout(() => setMessage(''), 1800)
    return () => clearTimeout(timeout)
  }, [message])

  const copied = message === '已复制'
  const Icon = copied ? Check : Copy
  return (
    <button
      type="button" title={message || title} aria-label={message || title}
      onClick={async (event) => {
        const ok = await copyText(text, event.currentTarget)
        setMessage(ok ? '已复制' : '请手动复制')
      }}
      className={`inline-flex shrink-0 items-center gap-1.5 rounded-md px-1.5 py-1 text-xs hover:bg-white/10 ${copied ? 'text-emerald-300' : 'text-[#C9D1D9] hover:text-white'}`}
    >
      <Icon className="h-3.5 w-3.5" />
      <span aria-live="polite" className={iconOnly && !message ? 'sr-only' : ''}>{message || label}</span>
    </button>
  )
}
