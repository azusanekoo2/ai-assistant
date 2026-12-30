import { useEffect, useRef, useState } from 'react'
import { createGroup, deleteGroup, listGroups, loadGroup, updateGroup } from './api/documentGroups'

export default function useDocumentGroups({ current, onSelect, refreshLibrary }) {
  const [groups, setGroups] = useState([])
  const [busy, setBusy] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [action, setAction] = useState(null)
  const [revision, setRevision] = useState(0)
  const active = useRef(null)

  useEffect(() => {
    const controller = new AbortController()
    active.current = controller
    setBusy(true)
    setError('')
    setAction(null)
    setNotice('')
    listGroups(controller.signal).then((data) => {
      if (!controller.signal.aborted) setGroups(data.groups)
    }).catch(() => {
      if (!controller.signal.aborted) setError('未能加载资料组，请刷新重试。')
    }).finally(() => {
      if (active.current === controller) {
        active.current = null
        setBusy(false)
      }
    })
    return () => {
      active.current?.abort()
      active.current = null
    }
  }, [revision])

  const reload = () => {
    setRevision((v) => v + 1)
    refreshLibrary()
  }

  const edit = (kind, group) => {
    setError('')
    setNotice('')
    setAction(kind ? { kind, group } : null)
  }

  const execute = async (kind, group, name) => {
    if (active.current) return
    const controller = new AbortController()
    const { signal } = controller
    active.current = controller
    setBusy(true)
    setError('')
    setNotice('')
    try {
      if (kind === 'choose') {
        const checked = await loadGroup(group, signal)
        if (signal.aborted) return
        if (!checked.documents.length || !onSelect(checked)) {
          setError('资料列表已变化，请刷新后重新选择。')
        }
        return
      }
      if (kind === 'remove') {
        await deleteGroup(group, signal)
        if (signal.aborted) return
        setGroups((old) => old.filter((item) => item.id !== group.id))
        setNotice('已删除资料组，原文档保留。')
      } else {
        const ids = current.map((doc) => doc.id)
        const next = kind === 'create'
          ? await createGroup(name, ids, signal)
          : await updateGroup(group, kind === 'rename' ? { name } : { ids }, signal)
        if (signal.aborted) return
        setGroups((old) => [next, ...old.filter((item) => item.id !== next.id)])
        setNotice(kind === 'create' ? '已保存资料组' : '已更新资料组')
      }
      setAction(null)
    } catch (err) {
      if (signal.aborted) return
      const message = err.status ? err.message : '连接中断，请刷新核对操作结果。'
      setError(message)
    } finally {
      if (active.current === controller) {
        active.current = null
        setBusy(false)
      }
    }
  }

  return { groups, busy, error, notice, action, reload, edit, execute }
}
