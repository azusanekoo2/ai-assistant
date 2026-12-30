import assert from 'node:assert/strict'
import test from 'node:test'
import { pinFirst } from '../src/useSessionList.js'
import { deleteSession, editSession, fetchSessionDetails } from '../src/api/chat.js'
import { setStoredToken } from '../src/api/http.js'

let token = ''
Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: {
  getItem: () => token, setItem: (_, value) => { token = value }, removeItem: () => { token = '' },
} })

test('pins keep activity order within both groups and leave the initial session intact', () => {
  const initial = Object.freeze([
    { id: 'recent' }, { id: 'pin', pinned: true }, { id: 'other', pinned: false }, { id: 'older', pinned: true },
  ])
  assert.deepEqual(pinFirst(initial).map(s => s.id), ['pin', 'older', 'recent', 'other'])
  assert.equal(initial[0].id, 'recent')
})

test('session details, edits and deletes are bound to the active account and confirm the version', async () => {
  setStoredToken('owner')
  const calls = []
  globalThis.fetch = async (url, options) => {
    assert.equal(options.headers.get('Authorization'), 'Bearer owner')
    assert.ok(options.signal)
    calls.push([options.method || 'GET', url, options.body && JSON.parse(options.body)])
    return Response.json({})
  }
  const id = 'A/B'
  const path = '/api/sessions/A%2FB'
  const { signal } = new AbortController()
  const changes = { revision: 2, title: '旧问题', pinned: true }
  await fetchSessionDetails(id, signal)
  await editSession(id, changes, signal)
  await deleteSession(id, 3, signal)
  await deleteSession(id)
  assert.deepEqual(calls, [
    ['GET', path, undefined],
    ['PATCH', path, changes],
    ['DELETE', path + '?revision=3', undefined],
    ['DELETE', path, undefined],
  ])
})

test('a stale session cannot be deleted or updated with an implicit retry', async () => {
  setStoredToken('owner')
  let calls = 0
  globalThis.fetch = async () => {
    calls++
    return Response.json({ detail: '对话已更新' }, { status: 409 })
  }
  await assert.rejects(deleteSession('abc', 3), { status: 409 })
  await assert.rejects(editSession('abc', { pinned: true, revision: 3 }), { status: 409 })
  assert.equal(calls, 2)
})
