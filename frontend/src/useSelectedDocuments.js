import { useEffect, useMemo, useState } from 'react'
import { resolveDocuments } from './api/documents.js'
import { unavailableIds, verifiedRows } from './libraryCatalog.js'

// 只核对当前首页之外的选择。刷新、改名、切换对话或账号时，旧结果不能使新范围可用。
export default function useSelectedDocuments(ids, catalog) {
  const { documents, paged } = catalog
  const missing = JSON.stringify(paged ? unavailableIds(ids, documents) : [])
  const [retry, setRetry] = useState(0)
  const request = useMemo(() => {
    const list = JSON.parse(missing)
    return list.length ? { ids: list } : null
  }, [missing, documents, retry])
  const [result, setResult] = useState(null)
  const current = request && result?.request === request ? result : null

  useEffect(() => {
    if (!request) return
    const controller = new AbortController()
    const { signal } = controller
    resolveDocuments(request.ids, signal).then(({ documents: rows }) => {
      if (!signal.aborted) setResult({ request, rows: verifiedRows(request.ids, rows) })
    }).catch(() => {
      if (!signal.aborted) setResult({ request, error: true })
    })
    return () => controller.abort()
  }, [request])

  const available = useMemo(() => current?.rows ? [...documents, ...current.rows] : documents,
    [documents, current])
  return {
    available, pending: Boolean(request && !current), error: Boolean(current?.error),
    reload: () => setRetry((n) => n + 1),
  }
}
