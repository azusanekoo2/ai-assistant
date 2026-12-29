import { useEffect, useState } from 'react'
import { fetchReferences } from './api/documents.js'

/** 引用记录是需要时读取的快照。文件切换期间不保留上一个文件的数字和会话标题。 */
export default function useReferences(id, offset = 0, limit = 5) {
  const [data, setData] = useState(null)
  const [retry, setRetry] = useState(0)
  useEffect(() => {
    if (!id) return
    const controller = new AbortController()
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(8000)])
    const key = { id, offset, limit, retry }
    fetchReferences(id, signal, offset, limit).then((result) => {
      if (!controller.signal.aborted) setData({ ...key, result })
    }).catch((error) => {
      if (!controller.signal.aborted) setData({ ...key, error })
    })
    return () => controller.abort()
  }, [id, offset, limit, retry])
  const fresh = id && data?.id === id && data.offset === offset && data.limit === limit && data.retry === retry
  return {
    loading: Boolean(id && !fresh),
    error: fresh ? data.error : null,
    result: fresh ? data.result : null,
    reload: () => setRetry((n) => n + 1),
  }
}
