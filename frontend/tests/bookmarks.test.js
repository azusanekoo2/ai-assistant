import assert from 'node:assert/strict'
import test from 'node:test'
import { bookmarkAt, saveBookmark, removeBookmark, searchBookmarks } from '../src/api/bookmarks.js'
import { deleteDocument } from '../src/api/documents.js'
import { setStoredToken } from '../src/api/http.js'

const storage = new Map()
Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: {
  getItem: (key) => storage.get(key), setItem: (key, value) => storage.set(key, value),
  removeItem: (key) => storage.delete(key),
} })

test('bookmark bodies contain only required fields, never send note/search text in the URL', async () => {
  const controller = new AbortController()
  const signal = controller.signal
  const calls = []
  const note = '私有笔记\n待确认 A-50%_B'
  const draft = { doc_id: 'doc/id', chunk_index: 9, filename: '内部.md', content: '原文' }
  const item = { ...draft, note: '旧备注', id: 'item/id', revision: 3 }
  setStoredToken('current')
  globalThis.fetch = async (url, options) => {
    assert.equal(options.cache, 'no-store')
    assert.equal(options.headers.get('Authorization'), 'Bearer current')
    assert.equal(options.signal.aborted, false)
    calls.push([url, options.method || 'GET', options.body && JSON.parse(options.body)])
    return Response.json({ ok: true })
  }
  await bookmarkAt('doc/id', 9, signal)
  await saveBookmark(draft, note, signal)
  await saveBookmark(item, note, signal)
  await searchBookmarks({ query: '  私人  ', onlyNotes: true, offset: 8, documentIds: ['doc/id'] }, signal)
  await removeBookmark(item, signal)
  await deleteDocument('doc/id')
  await deleteDocument('doc/id', 7)
  assert.deepEqual(calls, [
    ['/api/documents/doc%2Fid/chunks/9/bookmark', 'GET', undefined],
    ['/api/bookmarks', 'POST', { doc_id: 'doc/id', chunk_index: 9, note }],
    ['/api/bookmarks/item%2Fid', 'PATCH', { revision: 3, note }],
    ['/api/bookmarks/search', 'POST', {
      query: '私人', only_notes: true, offset: 8, limit: 8, document_ids: ['doc/id'],
    }],
    ['/api/bookmarks/item%2Fid?revision=3', 'DELETE', undefined],
    ['/api/documents/doc%2Fid', 'DELETE', undefined],
    ['/api/documents/doc%2Fid?bookmark_revision=7', 'DELETE', undefined],
  ])
})

test('late notes cannot be displayed or submitted under another account', async () => {
  const received = Promise.withResolvers()
  const pending = Promise.withResolvers()
  const signal = new AbortController().signal
  setStoredToken('original')
  globalThis.fetch = async (_, options) => ({
    ok: true, json() { received.resolve(options.signal); return pending.promise },
  })
  const request = bookmarkAt('id', 3, signal)
  const lifetime = await received.promise
  setStoredToken('second')
  pending.resolve({ note: 'original only' })
  await assert.rejects(request, { name: 'AbortError' })
  assert.ok(lifetime.aborted)
  storage.set('ai_assistant_token', 'third')
  globalThis.fetch = async () => assert.fail('must not send')
  await assert.rejects(saveBookmark({ id: 'abc', revision: 2 }, '原账号备注', signal), { name: 'AbortError' })
})

test('stale notes and deletion acknowledgements are never retried automatically', async () => {
  const signal = new AbortController().signal
  const action = { id: 'abc', revision: 1 }
  let calls = 0
  setStoredToken('active')
  globalThis.fetch = async () => {
    calls++
    return Response.json({ detail: '版本已更新' }, { status: 409 })
  }
  for (const invoke of [
    () => saveBookmark(action, '修改', signal),
    () => removeBookmark(action, signal),
    () => deleteDocument('d', 1),
  ]) await assert.rejects(invoke(), { status: 409, message: '版本已更新' })
  assert.equal(calls, 3)
})
