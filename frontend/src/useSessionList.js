import { useEffect, useMemo, useState } from 'react'
import { fetchSessions } from './api/chat.js'

// 接口按消息时间返回。只在侧栏做稳定分组，登录仍打开最近活动的对话。
export function pinFirst(items) {
  return [...items.filter((item) => item.pinned), ...items.filter((item) => !item.pinned)]
}

export default function useSessionList(initial) {
  const [all, setAll] = useState(initial)
  const [query, setQuery] = useState('')
  const [revision, setRevision] = useState(0)
  const [response, setResponse] = useState(null)
  const term = query.trim()
  const refresh = () => setRevision((n) => n + 1)

  useEffect(() => {
    // 登录时已加载过列表，后续只在搜索或资料变更时请求。
    if (!term && !revision) return
    const controller = new AbortController()
    const timer = setTimeout(async () => {
      try {
        const rows = await fetchSessions(term, controller.signal)
        if (controller.signal.aborted) return
        if (!term) setAll(rows)
        setResponse({ term, revision, rows })
      } catch (err) {
        if (!controller.signal.aborted) setResponse({ term, revision, error: err })
      }
    }, term ? 200 : 0)
    return () => {
      controller.abort()
      clearTimeout(timer)
    }
  }, [term, revision])

  const current = response?.term === term && response?.revision === revision ? response : null
  const rows = term ? current?.rows : all
  const visible = useMemo(() => pinFirst(rows || []), [rows])

  const search = (next) => {
    if (next.trim() !== term) refresh()
    setQuery(next)
  }
  const upsert = (session, moved = false) => {
    setAll((prev) => {
      if (moved || !prev.some((item) => item.id === session.id)) {
        return [session, ...prev.filter((item) => item.id !== session.id)]
      }
      return prev.map((item) => item.id === session.id ? { ...item, ...session } : item)
    })
    if (!moved || term) refresh()
  }
  const remove = (id) => {
    setAll((prev) => prev.filter((item) => item.id !== id))
    refresh()
  }
  return {
    visible, query, search, refresh, upsert, remove, error: current?.error,
    searching: Boolean(term && !current),
  }
}
