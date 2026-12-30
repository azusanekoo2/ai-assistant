import { useEffect, useState } from 'react'
import { searchDocuments } from './api/documents.js'

export default function useLibrarySearch(term, documents) {
  const [results, setResults] = useState([])
  const [cursor, setCursor] = useState(null)
  const offset = cursor?.docs === documents ? cursor.offset : 0
  const [more, setMore] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)

  useEffect(() => {
    if (!term) {
      setBusy(false)
      setError('')
      return
    }
    const controller = new AbortController()
    setBusy(true)
    setError('')
    const timer = setTimeout(async () => {
      try {
        const data = await searchDocuments(term, offset, controller.signal)
        if (controller.signal.aborted) return
        setResults((prev) => offset ? [...prev, ...data.documents] : data.documents)
        setMore(data.has_more)
      } catch (err) {
        if (!controller.signal.aborted) setError(err.message)
      } finally {
        if (!controller.signal.aborted) setBusy(false)
      }
    }, offset ? 0 : 220)
    return () => {
      clearTimeout(timer)
      controller.abort()
    }
  }, [term, offset, documents, retry])

  return {
    results: term ? results : documents, busy, error, more: Boolean(term) && more,
    loadMore: () => setCursor({ docs: documents, offset: results.length }),
    reset: () => { setCursor(null); setResults([]); setMore(false) },
    reload: () => setRetry((n) => n + 1),
  }
}
