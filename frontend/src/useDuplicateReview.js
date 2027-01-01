import { useEffect, useMemo, useState } from 'react'
import { fetchDuplicateGroups } from './api/documents.js'
import { duplicatePages, duplicateRows } from './duplicatePages'
import useSelectedDocuments from './useSelectedDocuments'

export default function useDuplicateReview(active, catalog, limit, refreshing) {
  const { documents, cursor } = catalog
  const [data, setData] = useState(null)
  const [retry, setRetry] = useState(0)
  const [index, setIndex] = useState(0)
  // 小资料库重命名只换名称。大资料库首页不反映其他页的变更，刷新后重新检查。
  const members = useMemo(() => cursor ? documents : JSON.stringify(documents.map((d) => d.id).sort()),
    [documents, cursor])
  useEffect(() => {
    if (!active) {
      setData(null)
      setIndex(0)
      return
    }
    // 打开查重时会同步刷新首页。等刷新落定再读分组，慢网络下也只扫描一次正文。
    if (refreshing) {
      setData(null)
      return
    }
    const controller = new AbortController()
    const timer = setTimeout(async () => {
      try {
        const { groups, skipped } = await fetchDuplicateGroups(controller.signal)
        if (controller.signal.aborted) return
        const pages = duplicatePages(groups, limit)
        setIndex((n) => Math.min(n, Math.max(0, pages.length - 1)))
        setData({ total: groups.length, pages, skipped, members, retry })
      } catch (error) {
        if (!controller.signal.aborted) setData({ error, members, retry })
      }
    }, 120)
    return () => {
      clearTimeout(timer)
      controller.abort()
    }
  }, [members, active, retry, limit, refreshing])
  const current = active && !refreshing && data?.members === members && data?.retry === retry ? data : null
  const page = current?.pages?.[index]
  // 跨页时重新核对本页全部成员，避免在回到首页时仍显示已被其他窗口删除的文件。
  const verification = useMemo(() => cursor ? { documents: [], paged: true } : catalog, [cursor, catalog, current])
  const check = useSelectedDocuments(page?.ids || [], verification)
  const ready = page && !check.pending && !check.error
  const singlePage = current?.pages?.length === 1
  const rows = useMemo(() => ready ? duplicateRows(page, check.available, singlePage) : { results: [] },
    [page, ready, check.available, singlePage])
  return {
    ...rows, total: singlePage ? rows.total : current?.total, skipped: current?.skipped,
    busy: active && (!current || check.pending), error: current?.error || check.error,
    reload: check.error ? check.reload : () => setRetry((n) => n + 1),
    key: current, number: index + 1, pageCount: current?.pages?.length || 0,
    goTo: (number) => {
      if (Number.isInteger(number) && number > 0 && number <= current?.pages?.length) setIndex(number - 1)
    },
  }
}
