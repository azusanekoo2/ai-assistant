import { useEffect, useMemo, useState } from 'react'
import { fetchDuplicateGroups } from './api/documents.js'

// 结果只包含本账号文档 ID。任何时候都使用最新的文档名和索引类型，忽略已经消失的记录。
export function groupRows(groups, documents) {
  const byId = new Map(documents.map((doc) => [doc.id, doc]))
  const results = []
  let total = 0
  let outdated = false
  for (const ids of groups) {
    const available = ids.map((id) => byId.get(id)).filter(Boolean)
    if (ids.length !== available.length) outdated = true
    if (available.length < 2) continue
    total++
    for (const [i, doc] of available.entries()) {
      results.push({ ...doc, group: total, groupSize: i === 0 ? available.length : null })
    }
  }
  return { results, total, outdated }
}

export default function useDuplicateReview(active, documents) {
  const [data, setData] = useState(null)
  const [retry, setRetry] = useState(0)
  // 重命名和语义升级不改变任何片段。只在进入、重试或文档增删后重查。
  const members = useMemo(() => documents.map((d) => d.id).sort().join(','), [documents])
  useEffect(() => {
    if (!active) {
      setData(null)
      return
    }
    const controller = new AbortController()
    const timer = setTimeout(async () => {
      try {
        const response = await fetchDuplicateGroups(controller.signal)
        if (!controller.signal.aborted) setData({ ...response, members, retry })
      } catch (err) {
        if (!controller.signal.aborted) setData({ error: err, members, retry })
      }
    }, 120)
    return () => {
      clearTimeout(timer)
      controller.abort()
    }
  }, [members, active, retry])
  const current = data?.members === members && data?.retry === retry ? data : null
  const rows = useMemo(() => current?.groups ? groupRows(current.groups, documents)
    : { results: [], total: 0 }, [current, documents])
  return {
    ...rows, busy: active && !current, error: current?.error, skipped: current?.skipped,
    reload: () => setRetry((n) => n + 1),
  }
}
