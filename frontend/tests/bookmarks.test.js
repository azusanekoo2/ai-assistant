import assert from 'node:assert/strict'
import test from 'node:test'
import { bookmarkAt, exportBookmarks, previewBookmarks, saveBookmark, removeBookmark, searchBookmarks } from '../src/api/bookmarks.js'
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

test('bookmark export filters match the list but exclude pagination and require explicit field opt-ins', async () => {
  const request = { query: '  私密检索  ', onlyNotes: true, documentIds: ['private/id'], limit: 8, offset: 16 }
  const plan = 'a'.repeat(64)
  const info = { total: 18, document_count: 1, note_count: 18, plan_id: plan }
  const signal = new AbortController().signal
  const body = { query: '私密检索', document_ids: ['private/id'], only_notes: true }
  const calls = []
  setStoredToken('user')
  globalThis.fetch = async (url, options) => {
    assert.equal(options.method, 'POST')
    assert.equal(options.cache, 'no-store')
    assert.equal(options.headers.get('Authorization'), 'Bearer user')
    assert.equal(options.headers.get('Content-Type'), 'application/json')
    assert.equal(options.signal.aborted, false)
    calls.push([url, JSON.parse(options.body)])
    if (url.endsWith('/preview')) return Response.json(info)
    return Response.json({ ok: true })
  }
  assert.deepEqual(await previewBookmarks(request, signal), info)
  const format = 'json'
  const first = await exportBookmarks(request, { plan, format, includeContent: 'true', includeNotes: 1 }, signal)
  assert.deepEqual(JSON.parse(await first.text()), { ok: true })
  await exportBookmarks(request, { plan, format, includeContent: true, includeNotes: true }, signal)
  const accepted = { ...body, plan_id: plan, format, confirmed: true }
  assert.deepEqual(calls, [
    ['/api/bookmarks/export/preview', body],
    ['/api/bookmarks/export', { ...accepted, include_content: false, include_notes: false }],
    ['/api/bookmarks/export', { ...accepted, include_content: true, include_notes: true }],
  ])
})

test('malformed previews, unsupported downloads and stale plans never trigger an automatic fallback', async () => {
  setStoredToken('user')
  const signal = new AbortController().signal
  const request = { query: '' }
  const plan = '8'.repeat(64)
  const info = { total: 9, document_count: 3, note_count: 2, plan_id: plan }
  for (const patch of [{ note_count: 10 }, { total: -1 }, { plan_id: null }, { total: 0 },
    { document_count: 0 }, { document_count: 12 }, { plan_id: {} }, { total: '9' }]) {
    globalThis.fetch = async () => Response.json({ ...info, ...patch })
    await assert.rejects(previewBookmarks(request, signal), /核对收藏失败/)
  }
  let calls = 0
  globalThis.fetch = async () => {
    calls++
    return calls === 1 ? new Response('<html>not a file</html>', { headers: { 'Content-Type': 'text/html' } })
      : Response.json({ detail: '重新核对' }, { status: 409 })
  }
  await assert.rejects(exportBookmarks(request, { plan: 'abc', format: 'txt' }, signal), /重新核对/)
  await assert.rejects(exportBookmarks(request, { plan, format: 'html' }, signal), /下载格式/)
  assert.equal(calls, 0)
  await assert.rejects(exportBookmarks(request, { plan, format: 'txt' }, signal), /导出内容无效/)
  await assert.rejects(exportBookmarks(request, { plan, format: 'json' }, signal), { status: 409 })
  assert.equal(calls, 2)
})

test('switching account while downloading sensitive bookmark data rejects the previous file', async () => {
  setStoredToken('first')
  const reading = Promise.withResolvers()
  const file = Promise.withResolvers()
  globalThis.fetch = async (_, options) => ({
    ok: true, blob() { reading.resolve(options.signal); return file.promise },
  })
  const result = exportBookmarks({ query: '' }, {
    plan: '9'.repeat(64), format: 'json', includeNotes: true, includeContent: true,
  }, new AbortController().signal)
  const signal = await reading.promise
  setStoredToken('second')
  assert.ok(signal.aborted)
  file.resolve(new Blob(['{"note":"私人备注"}'], { type: 'application/json' }))
  await assert.rejects(result, { name: 'AbortError' })
})
