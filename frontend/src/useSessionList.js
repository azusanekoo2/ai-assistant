import { useEffect, useMemo, useReducer } from 'react'
import { fetchSessionPage } from './api/chat.js'

// 新接口按置顶优先分页。旧版服务仍按活动时间返回，保留组内顺序。
export function pinFirst(items) {
  return [...items.filter((item) => item.pinned), ...items.filter((item) => !item.pinned)]
}

export function sessionListState(page) {
  return { sessions: page.sessions, next: page.next, query: '', request: null, failed: null, position: 0 }
}

function start(state, cursor = null) {
  return { ...state, request: { term: state.query.trim(), cursor }, failed: null }
}

function append(previous, incoming) {
  // 在另一个标签页取消置顶后，同一条会话可能再次越过分页边界。仅保留最新版。
  const revisions = new Map(previous.map((row) => [row.id, row.revision]))
  const fresh = incoming.filter((row) => !revisions.has(row.id) || row.revision > revisions.get(row.id))
  const replacing = new Set(fresh.map((row) => row.id))
  return [...previous.filter((row) => !replacing.has(row.id)), ...fresh]
}

export function sessionListReducer(state, action) {
  switch (action.type) {
    case 'search': {
      const next = { ...state, query: action.query }
      if (action.query.trim() === state.query.trim()) return next
      return start({ ...next, sessions: [], next: null })
    }
    case 'more':
      return state.next && !state.request ? start(state, state.next) : state
    case 'refresh':
      return start(state)
    case 'retry':
      return state.failed ? start(state, state.failed.cursor) : state
    case 'loaded': {
      if (state.request !== action.request) return state
      const { sessions, next } = action.page
      return {
        ...state, sessions: action.request.cursor ? append(state.sessions, sessions) : sessions,
        next, request: null,
      }
    }
    case 'failed':
      if (state.request !== action.request) return state
      return { ...state, request: null, failed: action.request }
    case 'remove':
      return start({ ...state, sessions: state.sessions.filter((item) => item.id !== action.id) })
    case 'upsert': {
      const { session, moved } = action
      if (state.query.trim()) return start({ ...state, sessions: [], next: null })
      const existing = state.sessions.find((item) => item.id === session.id)
      if (existing && existing.revision > session.revision) return state
      const sessions = moved || !existing
        ? [session, ...state.sessions.filter((item) => item.id !== session.id)]
        : state.sessions.map((item) => item.id === session.id ? { ...item, ...session } : item)
      const reordered = !existing || existing.pinned !== session.pinned || existing.updated_at !== session.updated_at
      const next = {
        ...state, sessions, request: null, failed: null,
        position: moved || reordered ? state.position + 1 : state.position,
      }
      // 仅改名时保留已展开的页。置顶改变排序，需重新确定第一页的游标。
      return !moved && reordered ? start(next) : next
    }
    default:
      return state
  }
}

export default function useSessionList(initial, identity) {
  const [state, dispatch] = useReducer(sessionListReducer, initial, sessionListState)
  const { sessions, query, request, failed, next } = state
  const visible = useMemo(() => pinFirst(sessions), [sessions])

  useEffect(() => {
    if (!request) return
    const controller = new AbortController()
    const active = AbortSignal.any([identity, controller.signal])
    const timer = setTimeout(async () => {
      try {
        const signal = AbortSignal.any([active, AbortSignal.timeout(20_000)])
        const page = await fetchSessionPage({ ...request, paged: initial.paged, signal })
        if (!active.aborted) dispatch({ type: 'loaded', request, page })
      } catch {
        if (!active.aborted) dispatch({ type: 'failed', request })
      }
    }, request.term && !request.cursor ? 200 : 0)
    return () => {
      controller.abort()
      clearTimeout(timer)
    }
  }, [request, identity, initial.paged])

  return {
    visible, query, position: state.position, error: Boolean(failed), failedMore: Boolean(failed?.cursor),
    loading: Boolean(request && !request.cursor), hasMore: Boolean(next), loadingMore: Boolean(request?.cursor),
    search: (value) => dispatch({ type: 'search', query: value }),
    refresh: () => dispatch({ type: 'refresh' }),
    retry: () => dispatch({ type: 'retry' }),
    loadMore: () => dispatch({ type: 'more' }),
    upsert: (session, moved = false) => dispatch({ type: 'upsert', session, moved }),
    remove: (id) => dispatch({ type: 'remove', id }),
  }
}
