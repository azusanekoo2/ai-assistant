import test from 'node:test'
import assert from 'node:assert/strict'
import { afterImport, afterRemoval, unavailableIds, verifiedRows } from '../src/libraryCatalog.js'
import { fetchDocumentPage, fetchDuplicateGroups, fetchLibrary, resolveDocuments } from '../src/api/documents.js'
import { setStoredToken } from '../src/api/http.js'

let token
Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: {
  getItem: () => token, setItem: (_, value) => { token = value },
} })

const docs = Array.from({ length: 40 }, (_, i) => ({ id: 'd' + i, filename: 'doc' + i + '.md' }))
const cursor = { id: docs.at(-1).id, created_at: '2026-01-01' }

test('first page keeps real count, cursor and pending uploads without breaking older deployments', async () => {
  setStoredToken('reader')
  const jobs = [{ upload_id: 'task' }]
  for (const paged of [true, false]) {
    globalThis.fetch = async (path, options) => {
      assert.equal(path, '/api/documents?limit=40')
      assert.equal(options.headers.get('Authorization'), 'Bearer reader')
      assert.equal(options.cache, 'no-store')
      return Response.json({ documents: docs, pending_uploads: jobs, ...(paged ? { total: 92, next_cursor: cursor } : {}) })
    }
    const result = await fetchLibrary()
    assert.deepEqual(result, {
      catalog: { documents: docs, total: paged ? 92 : 40, paged, cursor: paged ? cursor : null }, pendingUploads: jobs,
    })
  }
})

test('private search and selected document identifiers are only sent in POST bodies', async () => {
  setStoredToken('reader')
  const signal = new AbortController().signal
  const seen = []
  const term = '私人安排 / ?'
  const filters = { index_mode: 'keyword', file_type: 'md', saved: 'notes', search_in: 'content' }
  globalThis.fetch = async (path, options) => {
    assert.equal(options.cache, 'no-store')
    assert.equal(options.method, 'POST')
    assert.equal(options.headers.get('Authorization'), 'Bearer reader')
    seen.push([path, JSON.parse(options.body)])
    return Response.json({ documents: [] })
  }
  await fetchDocumentPage({ term, filters, cursor }, signal)
  await resolveDocuments(['one', 'two'], signal)
  assert.deepEqual(seen, [
    ['/api/documents/page', { query: term, ...filters, cursor, limit: 40 }],
    ['/api/documents/resolve', { document_ids: ['one', 'two'] }],
  ])
})

test('a delayed selection must not survive a change of account', async () => {
  setStoredToken('first')
  const deferred = Promise.withResolvers()
  globalThis.fetch = async () => deferred.promise
  const pending = resolveDocuments(['old'], new AbortController().signal)
  setStoredToken('another')
  deferred.resolve(Response.json({ documents: [{ id: 'old', filename: 'previous.md' }] }))
  await assert.rejects(pending, { name: 'AbortError' })
})

test('off-page duplicate detail is opt-in and contains no query or ID in the URL', async () => {
  setStoredToken('reader')
  const paths = []
  globalThis.fetch = async (path) => {
    paths.push(path)
    return Response.json({ groups: [] })
  }
  await fetchDuplicateGroups()
  await fetchDuplicateGroups(undefined, true)
  assert.deepEqual(paths, ['/api/documents/duplicates', '/api/documents/duplicates?details=true'])
})

test('recent records merge at most once and never pretend a partial update is a complete page', () => {
  const partial = { documents: docs, paged: true, total: 97, cursor }
  const fresh = { id: 'new', filename: 'new.txt' }
  const reused = { ...docs[3], reused: true }
  for (const row of [fresh, reused, { id: 'older', reused: false }]) {
    const next = afterImport(partial, row)
    assert.ok(next.stale)
    assert.equal(next.total, 97)
    assert.equal(next.cursor, cursor)
    assert.equal(next.documents.length, 40)
    assert.deepEqual(next.documents.map((d) => d.id), docs.map((d) => d.id))
  }
  assert.equal(afterImport(partial, reused).documents[3].reused, true)
  assert.equal(docs[3].reused, undefined)
  assert.ok(afterImport({ ...partial, total: 40, cursor: null }, fresh).stale)
  const small = { documents: [docs[0]], total: 1, paged: true, cursor: null }
  const current = afterImport(afterImport(small, fresh), fresh)
  assert.deepEqual(current, { ...small, documents: [fresh, docs[0]], total: 2 })
  const previous = afterImport({ ...partial, paged: false, total: 40, cursor: null }, fresh)
  assert.equal(previous.total, 41)
})

test('deletion on another page refreshes the count and does not remove other documents', () => {
  const partial = { documents: docs, paged: true, total: 97, cursor }
  const next = afterRemoval(partial, 'off-page')
  assert.equal(next.total, 96)
  assert.ok(next.stale)
  assert.deepEqual(next.documents, docs)
  const visible = afterRemoval(partial, docs[0].id)
  assert.deepEqual(visible.documents, docs.slice(1))
  assert.equal(visible.total, 96)
  assert.ok(visible.stale)
  const small = afterRemoval({ ...partial, total: 40, cursor: null }, 'no-such-record')
  assert.equal(small.total, 40)
  assert.ok(!small.stale)
})

test('only missing selection is verified and unrelated or duplicate results are refused', () => {
  assert.deepEqual(unavailableIds(['one', 'd3', 'two', 'one'], docs), ['one', 'two'])
  const ids = ['one', 'two']
  assert.deepEqual(verifiedRows(ids, [{ id: 'two' }]), [{ id: 'two' }])
  assert.throws(() => verifiedRows(ids, [{ id: 'other' }]))
  assert.throws(() => verifiedRows(ids, [{ id: 'one' }, { id: 'one' }]))
})
