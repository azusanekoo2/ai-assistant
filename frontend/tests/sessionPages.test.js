import assert from 'node:assert/strict'
import test from 'node:test'
import { pinFirst, sessionListReducer as reduce, sessionListState as init } from '../src/useSessionList.js'
import { fetchSessionPage, openRecentSession } from '../src/api/chat.js'
import { setStoredToken } from '../src/api/http.js'

let token = ''
Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: {
  getItem: () => token, setItem: (_, value) => { token = value }, removeItem: () => { token = '' },
} })
const pinned = { id: 'pin', title: '置顶', updated_at: '2024', pinned: true, revision: 2 }
const recent = { id: 'active', title: '最新', updated_at: '2026', pinned: false, revision: 3 }
const older = { ...recent, updated_at: '2025', id: 'older' }
const first = { sessions: [pinned, recent], next: { id: 'active', pinned: false, updated_at: '2026' } }
const load = (state, sessions, next = null) => reduce(state, {
  type: 'loaded', request: state.request, page: { sessions, next },
})

test('appends only once, retries the failed cursor and keeps the newest revision across pages', () => {
  let state = reduce(init(first), { type: 'more' })
  assert.equal(state.request.cursor, first.next)
  assert.equal(reduce(state, { type: 'more' }), state)
  const request = state.request
  state = reduce(state, { type: 'failed', request })
  assert.equal(state.sessions, first.sessions)
  state = reduce(state, { type: 'retry' })
  assert.deepEqual(state.request, request)
  assert.notEqual(state.request, request)
  assert.equal(reduce(state, { type: 'failed', request }), state)
  const unpinned = { ...pinned, pinned: false, revision: 3 }
  state = load(state, [{ ...recent, revision: 1 }, older, unpinned])
  assert.deepEqual(state.sessions, [recent, older, unpinned])
  assert.equal(reduce(state, { type: 'more' }), state)
})

test('switching query discards stale responses even on an A to B to A transition', () => {
  const search = (s, query) => reduce(s, { type: 'search', query })
  let state = search(init(first), '维修')
  const initial = state.request
  state = search(state, ' 维修 ')
  assert.equal(state.request, initial)
  state = reduce(load(state, [recent], first.next), { type: 'more' })
  const more = state.request
  assert.equal(more.term, '维修')
  state = search(state, '费用')
  assert.deepEqual(state.sessions, [])
  assert.equal(state.next, null)
  state = search(state, '维修')
  for (const stale of [initial, more]) {
    assert.equal(reduce(state, { type: 'loaded', request: stale, page: first }), state)
  }
  state = reduce(state, { type: 'failed', request: state.request })
  assert.deepEqual(reduce(state, { type: 'retry' }).request, initial)
  state = search(state, ' ')
  assert.equal(state.failed, null)
  assert.deepEqual(state.request, { term: '', cursor: null })
})

test('renames keep loaded pages, reordering resets the cursor and refresh reads the current query', () => {
  let state = reduce(init(first), { type: 'more' })
  const stale = state.request
  const rename = { ...recent, title: '改名', revision: 4 }
  state = reduce(state, { type: 'upsert', session: rename })
  assert.deepEqual(state.sessions, [pinned, rename])
  assert.equal(state.request, null)
  assert.equal(reduce(state, { type: 'loaded', request: stale, page: first }), state)
  assert.equal(reduce(state, { type: 'upsert', session: recent }), state)
  assert.equal(state.next, first.next)
  const moved = { ...rename, pinned: true, revision: 5 }
  state = reduce(state, { type: 'upsert', session: moved })
  assert.deepEqual(state.request, { term: '', cursor: null })
  state = load(state, [moved, pinned, older])
  state = reduce(state, { type: 'remove', id: moved.id })
  assert.deepEqual(state.sessions, [pinned, older])
  state = reduce(state, { type: 'search', query: '检索' })
  state = reduce(state, { type: 'upsert', session: moved, moved: true })
  assert.deepEqual(state.sessions, [])
  assert.equal(reduce(state, { type: 'refresh' }).request.term, '检索')
})

test('recent conversation outside of the pinned page opens and all cursors and queries stay out of URLs', async () => {
  const signal = setStoredToken('owner')
  const requests = []
  globalThis.fetch = async (url, options) => {
    assert.equal(options.headers.get('Authorization'), 'Bearer owner')
    assert.equal(options.cache, 'no-store')
    requests.push([url, options.method || 'GET', options.body && JSON.parse(options.body)])
    if (url.includes('messages')) return Response.json({ session: recent, messages: [{ id: 33 }] })
    return Response.json({ sessions: [pinned], latest: recent, next_cursor: first.next })
  }
  const { page, currentSession, history } = await openRecentSession(signal)
  assert.deepEqual(page.sessions, [pinned])
  assert.deepEqual(currentSession, recent)
  assert.equal(history.messages[0].id, 33)
  await fetchSessionPage({ cursor: page.next, term: ' 故障-校验 ', signal })
  assert.deepEqual(requests, [
    ['/api/sessions?limit=40', 'GET', undefined],
    ['/api/sessions/active/messages?limit=30', 'GET', undefined],
    ['/api/sessions/page', 'POST', { query: '故障-校验', cursor: first.next, limit: 40 }],
  ])
})

test('legacy service keeps activity order for startup and supports private search', async () => {
  const signal = setStoredToken('owner')
  const results = [
    { sessions: [recent, pinned] }, { messages: [] }, { sessions: [pinned] },
  ]
  const calls = []
  globalThis.fetch = async (url) => { calls.push(url); return Response.json(results.shift()) }
  const { currentSession, page } = await openRecentSession(signal)
  assert.equal(page.paged, false)
  assert.deepEqual(currentSession, recent)
  assert.deepEqual(pinFirst(page.sessions), [pinned, recent])
  await fetchSessionPage({ term: '标题', paged: page.paged, signal })
  assert.equal(calls.at(-1), '/api/sessions/search')
})

test('if another tab deleted the most recent conversation, retry startup once and use the new latest', async () => {
  const signal = setStoredToken('owner')
  const results = [
    { sessions: [pinned], next_cursor: first.next, latest: recent }, null,
    { sessions: [pinned], next_cursor: first.next, latest: older }, { messages: [] },
  ]
  globalThis.fetch = async () => {
    const value = results.shift()
    return Response.json(value, { status: value === null ? 404 : 200 })
  }
  const opened = await openRecentSession(signal)
  assert.deepEqual(opened.currentSession, older)
  assert.equal(results.length, 0)
  globalThis.fetch = async () => Response.json({}, { status: 503 })
  await assert.rejects(openRecentSession(signal), { status: 503 })
})

test('a late first page from another login cannot trigger history loading', async () => {
  const signal = setStoredToken('owner')
  let count = 0
  globalThis.fetch = async () => {
    count++
    setStoredToken('different-person')
    return Response.json({ sessions: [pinned], latest: recent, next_cursor: first.next })
  }
  await assert.rejects(openRecentSession(signal), { name: 'AbortError' })
  assert.equal(count, 1)
})
