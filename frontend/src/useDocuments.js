import { useCallback, useEffect, useRef, useState } from 'react'
import { afterImport, afterRemoval } from './libraryCatalog'
import useSelectedDocuments from './useSelectedDocuments'
import { deleteDocument, fetchLibrary, renameDocument } from './api/documents'
import { currentScope, focusScope, lastTarget, libraryWarning } from './documentScope'
import { passageRequest, positionsFromScope, validPassageScope } from './passageSelection'
import { basicFormats, wordFormats } from './documentFormats'
import { createUploadQueue } from './uploadQueue'

export default function useDocuments({ catalog: initialCatalog, pendingUploads, messages, identity }, backendInfo) {
  const [preferKeyword, setPreferKeyword] = useState(false)
  const formats = backendInfo.docxImport ? wordFormats : basicFormats
  const keywordOnly = preferKeyword || Boolean(backendInfo.keywordImport && !backendInfo.embeddingConfigured)
  const [catalog, setCatalog] = useState(initialCatalog)
  const { documents, total } = catalog
  const [jobs, setJobs] = useState([])
  const [error, setError] = useState('')
  const [refreshing, setRefreshing] = useState(false)
  const [panel, setPanel] = useState(null)
  const [removing, setRemoving] = useState(null)
  const [{ selected, libraryOnly }, setTarget] = useState(() => lastTarget(messages))
  const setScope = (docs, all = false) => setTarget({ selected: docs, libraryOnly: all })
  const verification = useSelectedDocuments(selected.map((d) => d.id), catalog)
  const scope = currentScope(selected, verification.available)
  const picking = scope.some((d) => d.focus?.mode === 'passages')
  const focus = picking ? passageRequest(positionsFromScope(scope)).document_focus : scope[0]?.focus
  const focusLimit = picking && !backendInfo.passageFocus ? 0 : backendInfo.focusLimit
  const setFocus = (value) => setScope(focusScope(scope, value))
  const warning = libraryOnly ? libraryWarning(backendInfo.libraryChat, total, scope) : ''
  const missing = Boolean(warning) || verification.pending || verification.error || scope.some((d) => d.missing) ||
    Boolean(focus && !focusLimit) ||
    (picking && (!validPassageScope(scope, focusLimit) || scope.length > backendInfo.maxSelected))
  const revision = useRef(0)
  const deleted = useRef(new Set())
  const refreshController = useRef(null)

  const [queue] = useState(() => createUploadQueue(setJobs, (doc) => {
    if (deleted.current.has(doc.id)) return
    revision.current++
    setCatalog((prev) => afterImport(prev, doc))
  }))

  useEffect(() => {
    // 切换凭证与 React 卸载之间也必须同步清空尚未发送的文件。
    const clear = () => {
      queue.clear()
      refreshController.current?.abort()
    }
    identity.addEventListener('abort', clear, { once: true })
    if (!identity.aborted) queue.restore(pendingUploads)
    return () => {
      identity.removeEventListener('abort', clear)
      clear()
    }
  }, [queue, identity, pendingUploads])

  const refresh = useCallback(async () => {
    if (identity.aborted) return
    refreshController.current?.abort()
    const controller = new AbortController()
    refreshController.current = controller
    const start = revision.current
    setRefreshing(true)
    setError('')
    try {
      const next = await fetchLibrary(controller.signal)
      if (!controller.signal.aborted && !identity.aborted && revision.current === start) {
        setCatalog(next.catalog)
        queue.restore(next.pendingUploads)
      }
    } catch (err) {
      if (!controller.signal.aborted && !identity.aborted) setError('刷新失败，请检查网络')
    } finally {
      if (!controller.signal.aborted) setRefreshing(false)
    }
  }, [identity, queue])

  useEffect(() => {
    if (!catalog.stale) return
    // 批量上传合并相邻的刷新请求。失败时保留现有列表，允许手动重试。
    const timer = setTimeout(refresh, 100)
    return () => clearTimeout(timer)
  }, [catalog, refresh])

  const rename = async (docId, filename) => {
    const renamed = await renameDocument(docId, filename)
    revision.current++
    setCatalog((prev) => ({ ...prev, documents: prev.documents.map((doc) =>
      doc.id === renamed.id ? { ...doc, ...renamed } : doc) }))
    queue.removed(docId)
  }

  const remove = async (docId, bookmarkRevision) => {
    setError('')
    try {
      await deleteDocument(docId, bookmarkRevision, identity)
    } catch (err) {
      if (err.name === 'AbortError') return
      if (err.status === 409) return false
      if (err.status !== 404) {
        setError(err.message)
        return
      }
    }
    revision.current++
    deleted.current.add(docId)
    queue.removed(docId, true)
    setCatalog((prev) => afterRemoval(prev, docId))
    setRemoving(null)
    if (panel) setPanel({})
    return true
  }

  const open = (id, chunk) => {
    setPanel({ id, chunk })
    refresh()
  }
  const confirmRemoval = (doc) => {
    setError('')
    setRemoving(doc)
  }

  return {
    catalog, documents, total, verification, jobs, queue, remove, refresh, refreshing, error, rename, identity,
    keywordOnly, setPreferKeyword, formats, addFiles: (files) => queue.add(files, keywordOnly, formats),
    reviewPassages: () => { setPanel({ reviewPassages: true }); refresh() },
    panel, open, close: () => setPanel(null), removing, confirmRemoval,
    scope, missing, focus, setFocus, focusLimit, setScope, libraryOnly, warning,
    restoreScope: (history) => setTarget(lastTarget(history)),
  }
}
