import { useEffect, useMemo, useState } from 'react'
import { fetchDocumentPage, LIBRARY_PAGE_SIZE, searchDocuments } from './api/documents.js'

const FIRST = [null]

export default function useLibrarySearch(term, filters, catalog, bookmarkVersion, active = true) {
  const [history, setHistory] = useState(null)
  const [response, setResponse] = useState(null)
  const [retry, setRetry] = useState(0)
  const { documents, cursor: next, paged } = catalog
  const filtered = Object.keys(filters).length > 0
  const savedVersion = filters.saved ? bookmarkVersion : 0
  // 只有同一次查询与同一份文档快照可以共享游标。条件改变后立即隐藏旧页。
  const context = useMemo(() => ({ term, filters, documents }), [term, filters, documents, savedVersion])
  const steps = history?.context === context ? history.steps : FIRST
  const cursor = steps.at(-1)
  const local = !term && !filtered && (!paged || !cursor)
  const request = useMemo(() => active && !local ? { term, filters, cursor } : null,
    [context, cursor, retry, active, local])
  const current = request && response?.request === request ? response : null

  useEffect(() => {
    if (!request) return
    const controller = new AbortController()
    const { signal } = controller
    const timer = setTimeout(async () => {
      try {
        const data = paged
          ? await fetchDocumentPage(request, signal)
          : await searchDocuments(term, cursor || 0, signal)
        if (signal.aborted) return
        setResponse({
          request, results: data.documents,
          after: paged ? data.next_cursor : data.has_more ? (cursor || 0) + data.documents.length : null,
        })
      } catch (err) {
        if (!signal.aborted) setResponse({ request, error: err })
      }
    }, term && !cursor ? 220 : 0)
    return () => {
      clearTimeout(timer)
      controller.abort()
    }
  }, [request, paged, term, cursor])

  const start = !paged && cursor ? cursor : 0
  const end = start + LIBRARY_PAGE_SIZE
  const localNext = paged ? next : end < documents.length ? end : null
  const after = local ? localNext : current?.after
  return {
    results: local ? documents.slice(start, end) : current?.results || [],
    filtered, error: current?.error, busy: Boolean(request && !current),
    more: Boolean(after), number: steps.length, key: context,
    next: () => after && setHistory({ context, steps: [...steps, after] }),
    previous: () => setHistory({ context, steps: steps.length > 1 ? steps.slice(0, -1) : FIRST }),
    reset: () => setHistory(null),
    reload: () => setRetry((n) => n + 1),
  }
}
