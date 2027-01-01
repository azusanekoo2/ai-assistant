import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { fetchSessionMessages } from './api/chat'

const narrow = () => window.innerWidth < 768

/** 会话、输入草稿和限定资料一起切换。只在本次登录的内存中保留未发送内容。 */
export default function useConversationHistory(initial, library, streamRef, setSidebarOpen) {
  const [currentSession, setCurrent] = useState(initial.currentSession)
  const active = useRef(currentSession?.id ?? null)
  const [messages, setMessages] = useState(initial.messages)
  const [input, setInput] = useState('')
  const [state, setState] = useState('ready')
  const [older, setOlder] = useState({ cursor: initial.beforeId, status: 'ready' })
  const [newer, setNewer] = useState({ status: 'ready' })
  const [targetId, setTargetId] = useState(null)
  const locate = useRef(null)
  const drafts = useRef(new Map())
  const history = useRef(null)
  const paging = useRef(null)
  const scroller = useRef(null)
  const content = useRef(null)
  const anchor = useRef(null)
  const follow = useRef(true)
  const [away, setAway] = useState(false)

  const trackPosition = () => {
    const el = scroller.current
    if (!el) return
    const near = !targetId && el.scrollHeight - el.scrollTop - el.clientHeight < 72
    follow.current = near
    setAway(!near)
  }

  const toBottom = () => {
    follow.current = true
    setAway(false)
    const el = scroller.current
    if (el) el.scrollTop = el.scrollHeight
  }

  const jumpTo = (id) => {
    const el = scroller.current
    const node = content.current?.querySelector(`[data-history-message="${id}"]`)
    if (!el || !node) return
    const bounds = node.getBoundingClientRect()
    const margin = Math.max(20, (el.clientHeight - bounds.height) / 2)
    el.scrollTop += bounds.top - el.getBoundingClientRect().top - margin
  }

  useLayoutEffect(() => {
    const el = scroller.current
    const position = anchor.current
    if (!el) return
    if (locate.current) {
      follow.current = false
      jumpTo(locate.current)
      locate.current = null
    } else if (position) {
      anchor.current = null
      if (position.node.isConnected) {
        el.scrollTop += position.node.getBoundingClientRect().top - position.top
        trackPosition()
      }
    } else if (follow.current) {
      el.scrollTop = el.scrollHeight
    }
  }, [messages])

  useEffect(() => {
    const observer = new ResizeObserver(() => {
      if (follow.current && scroller.current) scroller.current.scrollTop = scroller.current.scrollHeight
    })
    observer.observe(content.current)
    observer.observe(scroller.current)
    return () => observer.disconnect()
  }, [])

  useEffect(() => {
    const cancel = () => {
      streamRef.current?.abort()
      history.current?.abort()
      paging.current?.abort()
      drafts.current.clear()
    }
    initial.identity.addEventListener('abort', cancel, { once: true })
    return () => {
      initial.identity.removeEventListener('abort', cancel)
      cancel()
    }
  }, [initial.identity, streamRef])

  const keepDraft = () => {
    if (state !== 'ready' || targetId) return
    if (input) drafts.current.set(active.current, { input, scope: library.scope, libraryOnly: library.libraryOnly })
    else drafts.current.delete(active.current)
  }

  const switchTo = (session, { discard = false, target = null } = {}) => {
    if (discard) drafts.current.delete(active.current)
    else keepDraft()
    streamRef.current?.abort()
    history.current?.abort()
    paging.current?.abort()
    paging.current = null
    anchor.current = null
    locate.current = null
    setTargetId(target)
    setNewer({ status: 'ready' })
    follow.current = !target
    setAway(false)
    const id = session?.id ?? null
    active.current = id
    setCurrent(session)
    setMessages([])
    setOlder({ status: 'ready' })
    library.setScope([])
    setInput(drafts.current.get(id)?.input || '')
    setState(session ? 'loading' : 'ready')
    if (narrow()) setSidebarOpen(false)
  }

  const selectSession = async (session, options) => {
    switchTo(session, options)
    const controller = new AbortController()
    history.current = controller
    try {
      const data = await fetchSessionMessages(session.id, controller.signal, { around: options?.target })
      controller.signal.throwIfAborted()
      const draft = drafts.current.get(session.id)
      if (options?.target && data.target_id !== options.target) throw new Error('目标消息不可用')
      locate.current = data.target_id
      setMessages(data.messages || [])
      // 管理弹窗可能在加载历史期间保存了新标题，迟到的历史响应只补消息。
      setCurrent((prev) => prev?.id === session.id && prev.revision > data.session.revision
        ? prev : data.session)
      setNewer({ cursor: data.after_id, status: 'ready' })
      if (draft) library.setScope(draft.scope, draft.libraryOnly)
      else library.restoreScope(data.messages || [])
      setOlder({ cursor: data.before_id, status: 'ready' })
      setState('ready')
    } catch (err) {
      if (!controller.signal.aborted) setState(err.status === 404 ? 'missing' : 'error')
    }
  }

  const newChat = (options) => {
    switchTo(null, options)
    const draft = drafts.current.get(null)
    if (draft) library.setScope(draft.scope, draft.libraryOnly)
  }

  const loadPage = async (direction) => {
    const prepend = direction === 'before'
    const cursor = prepend ? older.cursor : newer.cursor
    const setPage = prepend ? setOlder : setNewer
    if (!cursor || paging.current || state !== 'ready' || !currentSession) return
    const controller = new AbortController()
    paging.current = controller
    setPage((prev) => ({ ...prev, status: 'loading' }))
    try {
      const page = await fetchSessionMessages(currentSession.id, controller.signal, { [direction]: cursor })
      controller.signal.throwIfAborted()
      if (prepend) {
        const first = content.current?.querySelector('[data-history-message]')
        if (first) anchor.current = { node: first, top: first.getBoundingClientRect().top }
      }
      setPage({ cursor: prepend ? page.before_id : page.after_id, status: 'ready' })
      setMessages((prev) => prepend ? [...page.messages, ...prev] : [...prev, ...page.messages])
    } catch {
      if (!controller.signal.aborted) setPage((prev) => ({ ...prev, status: 'error' }))
    } finally {
      if (paging.current === controller) paging.current = null
    }
  }

  const acceptSession = (session) => {
    drafts.current.delete(active.current)
    active.current = session.id
    setCurrent(session)
  }

  return {
    currentSession, messages, setMessages, input, setInput, state, older, scroller, content, away,
    selectSession, acceptSession, newChat, toBottom, trackPosition, newer, targetId,
    loadOlder: () => loadPage('before'), loadNewer: () => loadPage('after'),
    locateTarget: () => jumpTo(targetId),
    isActive: (id) => active.current === id,
    forgetDraft: (id) => drafts.current.delete(id),
    hasDraft: (id) => id === active.current ? Boolean(input) : drafts.current.has(id),
    updateMetadata: (next) => setCurrent((prev) => prev?.id === next.id ? { ...prev, ...next } : prev),
  }
}
