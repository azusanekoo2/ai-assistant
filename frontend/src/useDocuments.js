import { useEffect, useRef, useState } from 'react'
import { deleteDocument, fetchDocuments } from './api/documents'
import { createUploadQueue } from './uploadQueue'

export default function useDocuments(initialDocuments, identity) {
  const [documents, setDocuments] = useState(initialDocuments)
  const [jobs, setJobs] = useState([])
  const [error, setError] = useState('')
  const [refreshing, setRefreshing] = useState(false)
  const revision = useRef(0)
  const deleted = useRef(new Set())
  const refreshController = useRef(null)

  const [queue] = useState(() => createUploadQueue(setJobs, (doc) => {
    if (deleted.current.has(doc.id)) return
    revision.current++
    setDocuments((prev) => [doc, ...prev.filter((d) => d.id !== doc.id)])
  }))

  useEffect(() => {
    // 切换凭证与 React 卸载之间也必须同步清空尚未发送的文件。
    const clear = () => {
      queue.clear()
      refreshController.current?.abort()
    }
    identity.addEventListener('abort', clear, { once: true })
    return () => {
      identity.removeEventListener('abort', clear)
      clear()
    }
  }, [queue, identity])

  const refresh = async () => {
    refreshController.current?.abort()
    const controller = new AbortController()
    refreshController.current = controller
    const start = revision.current
    setRefreshing(true)
    setError('')
    try {
      const list = await fetchDocuments(controller.signal)
      if (!controller.signal.aborted && revision.current === start) setDocuments(list)
    } catch (err) {
      if (err.name !== 'AbortError') setError('刷新失败，请检查网络')
    } finally {
      if (!controller.signal.aborted) setRefreshing(false)
    }
  }

  const remove = async (docId) => {
    setError('')
    try {
      await deleteDocument(docId)
    } catch (err) {
      if (err.name === 'AbortError') return
      if (err.status !== 404) {
        setError(err.message)
        return
      }
    }
    revision.current++
    deleted.current.add(docId)
    queue.removed(docId)
    setDocuments((prev) => prev.filter((d) => d.id !== docId))
    return true
  }

  return { documents, jobs, queue, remove, refresh, refreshing, error }
}
