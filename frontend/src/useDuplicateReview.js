import { useEffect, useMemo, useState } from 'react'
import { fetchDuplicateGroups } from './api/documents.js'

// 仅用当前账号本次快照中的文档元信息填充组内 ID，忽略已经消失的记录。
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

export default function useDuplicateReview(active, documents, details = false) {
  const [data, setData] = useState(null)
  const [retry, setRetry] = useState(0)
  // 资料库超出一页时由服务端补齐重复成员。已加载全部资料时可在本地直接更新名称。
  const members = useMemo(() => details ? documents : documents.map((d) => d.id).sort().join(','),
    [documents, details])
  useEffect(() => {
    if (!active) {
      setData(null)
      return
    }
    const controller = new AbortController()
    const timer = setTimeout(async () => {
      try {
        const response = await fetchDuplicateGroups(controller.signal, details)
        if (!controller.signal.aborted) setData({ ...response, members, retry })
      } catch (err) {
        if (!controller.signal.aborted) setData({ error: err, members, retry })
      }
    }, 120)
    return () => {
      clearTimeout(timer)
      controller.abort()
    }
  }, [members, active, retry, details])
  const current = data?.members === members && data?.retry === retry ? data : null
  const rows = useMemo(() => current?.groups ? groupRows(current.groups, current.documents || documents)
    : { results: [], total: 0 }, [current, documents])
  return {
    ...rows, busy: active && !current, error: current?.error, skipped: current?.skipped,
    reload: () => setRetry((n) => n + 1),
  }
}
