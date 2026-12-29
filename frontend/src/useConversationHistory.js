import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { fetchSessionMessages } from './api/chat'

const narrow = () => window.innerWidth < 768

/** 会话、输入草稿和限定资料一起切换。只在本次登录的内存中保留未发送内容。 */
export default function useConversationHistory(initial, library, streamRef, setSidebarOpen) {
  const [currentSession, setCurrent] = useState(initial.sessions[0] || null)
  const active = useRef(currentSession?.id ?? null)
  const [messages, setMessages] = useState(initial.messages)
  const [input, setInput] = useState('')
  const [state, setState] = useState('ready')
  const [older, setOlder] = useState({ cursor: initial.beforeId, status: 'ready' })
  const drafts = useRef(new Map())
  const history = useRef(null)
  const previous = useRef(null)
  const scroller = useRef(null)
  const content = useRef(null)
  const anchor = useRef(null)
  const follow = useRef(true)
  const [away, setAway] = useState(false)

  const trackPosition = () => {
    const el = scroller.current
    if (!el) return
    const near = el.scrollHeight - el.scrollTop - el.clientHeight < 72
    follow.current = near
    setAway(!near)
  }

  const toBottom = () => {
    follow.current = true
    setAway(false)
    const el = scroller.current
    if (el) el.scrollTop = el.scrollHeight
  }

  useLayoutEffect(() => {
    const el = scroller.current
    const position = anchor.current
    if (!el) return
    if (position) {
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
      previous.current?.abort()
      drafts.current.clear()
    }
    initial.identity.addEventListener('abort', cancel, { once: true })
    return () => {
      initial.identity.removeEventListener('abort', cancel)
      cancel()
    }
  }, [initial.identity, streamRef])

  const keepDraft = () => {
    if (state !== 'ready') return
    if (input) drafts.current.set(active.current, { input, scope: library.scope })
    else drafts.current.delete(active.current)
  }

  const switchTo = (session, { discard = false } = {}) => {
    if (discard) drafts.current.delete(active.current)
    else keepDraft()
    streamRef.current?.abort()
    history.current?.abort()
    previous.current?.abort()
    previous.current = null
    anchor.current = null
    follow.current = true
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
      const data = await fetchSessionMessages(session.id, controller.signal)
      controller.signal.throwIfAborted()
      const draft = drafts.current.get(session.id)
      setMessages(data.messages || [])
      setCurrent(data.session)
      if (draft) library.setScope(draft.scope)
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
    if (draft) library.setScope(draft.scope)
  }

  const loadOlder = async () => {
    if (!older.cursor || previous.current || state !== 'ready' || !currentSession) return
    const controller = new AbortController()
    previous.current = controller
    setOlder((prev) => ({ ...prev, status: 'loading' }))
    try {
      const page = await fetchSessionMessages(currentSession.id, controller.signal, older.cursor)
      controller.signal.throwIfAborted()
      const first = content.current?.querySelector('[data-history-message]')
      if (first) anchor.current = { node: first, top: first.getBoundingClientRect().top }
      setOlder({ cursor: page.before_id, status: 'ready' })
      setMessages((prev) => [...page.messages, ...prev])
    } catch {
      if (!controller.signal.aborted) setOlder((prev) => ({ ...prev, status: 'error' }))
    } finally {
      if (previous.current === controller) previous.current = null
    }
  }

  const acceptSession = (session) => {
    drafts.current.delete(active.current)
    active.current = session.id
    setCurrent(session)
  }

  return {
    currentSession, messages, setMessages, input, setInput, state, older, scroller, content, away,
    selectSession, acceptSession, loadOlder, newChat, toBottom, trackPosition,
    isActive: (id) => active.current === id,
    forgetDraft: (id) => drafts.current.delete(id),
  }
}
