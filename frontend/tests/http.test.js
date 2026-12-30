import assert from 'node:assert/strict'
import test from 'node:test'
import { authFetch, authJson, setStoredToken, setUnauthorizedHandler, getStoredToken } from '../src/api/http.js'
import { exportSession, fetchSessions } from '../src/api/chat.js'
import {
  compareDocuments, readChunks, retrievePassages, searchDocuments, upgradeDocument, uploadDocument,
} from '../src/api/documents.js'

const store = new Map()
Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: {
  getItem: (key) => store.get(key), setItem: (key, value) => store.set(key, value),
  removeItem: (key) => store.delete(key),
} })

test('old 401 and late body must not clear the new account', async () => {
  setStoredToken('A')
  const delayed = Promise.withResolvers()
  const started = Promise.withResolvers()
  setUnauthorizedHandler(() => assert.fail('logout'))
  globalThis.fetch = async () => ({
    status: 401, ok: false, headers: new Headers(), json() { started.resolve(); return delayed.promise },
  })
  const response = authFetch('/api/documents', 'failed')
  await started.promise
  setStoredToken('B')
  delayed.resolve({ detail: 'old user expired' })
  await assert.rejects(response, { name: 'AbortError' })
  assert.equal(getStoredToken(), 'B')
})

test('current 401 clears the correct credential exactly once', async () => {
  let calls = 0
  setStoredToken('current')
  setUnauthorizedHandler(() => { calls++ })
  globalThis.fetch = async () => Response.json({ detail: 'auth expired' }, { status: 401 })
  await assert.rejects(authFetch('/api/documents', 'failed'), { status: 401 })
  assert.equal(calls, 1)
  assert.equal(getStoredToken(), '')
})

test('old tab cannot send a request with a different token before storage event', () => {
  setStoredToken('alice')
  store.set('ai_assistant_token', 'bob')
  globalThis.fetch = async () => assert.fail('must not send')
  return assert.rejects(authFetch('/api/documents', 'failed'), { name: 'AbortError' })
})

test('HTTP 409 retains task, retry header and backward compatible detail', async () => {
  const uploadId = 'a'.repeat(32)
  setStoredToken('A')
  globalThis.fetch = async (path, options) => {
    assert.equal(options.method, 'POST')
    assert.equal(options.headers.get('Authorization'), 'Bearer A')
    assert.equal(path, '/api/documents')
    return Response.json({ detail: 'pending', status: 'pending', upload_id: uploadId },
      { status: 409, headers: { 'Retry-After': '5' } })
  }
  const request = uploadDocument(new File(['a'], 'a.txt'), new AbortController().signal)
  await assert.rejects(request, { status: 409, uploadId, retryAfter: '5', message: 'pending' })
})

test('large uploads check only the digest on a fast hit or live job', async () => {
  setStoredToken('original')
  const file = new File([new Uint8Array(256 * 1024)], 'anything.PDF')
  const existing = { id: 'verified', reused: true, filename: 'first.pdf' }
  const pending = { status: 'pending', upload_id: 'b'.repeat(32), processed_chunks: 3, total_chunks: 8 }
  for (const result of [{ status: 'completed', document: existing }, pending]) {
    globalThis.fetch = async (path, options) => {
      assert.equal(path, '/api/documents/preflight')
      assert.equal(options.headers.get('Authorization'), 'Bearer original')
      const { kind, size, sha256 } = JSON.parse(options.body)
      assert.equal(kind, 'pdf')
      assert.equal(size, file.size)
      assert.equal(sha256, '8a39d2abd3999ab73c34db2476849cddf303ce389b35826850f9a700589b4a90')
      assert.ok(options.body.length < 128)
      return Response.json(result, { headers: { 'Retry-After': '3' } })
    }
    assert.deepEqual(await uploadDocument(file), result.document ?? { ...pending, reused: true, retryAfter: '3' })
  }
})

test('missing digest and old servers still send the file and accept 202', async () => {
  setStoredToken('original')
  const file = new File([new Uint8Array(256 * 1024)], 'file.md')
  for (const status of [200, 404, 405]) {
    let posts = 0
    globalThis.fetch = async (path, options) => {
      if (path.endsWith('/preflight')) {
        assert.equal(JSON.parse(options.body).kind, 'text')
        return Response.json({ status: 'missing' }, { status })
      }
      posts++
      assert.equal(options.headers.get('Prefer'), 'respond-async')
      assert.equal(options.body.get('file').size, file.size)
      return Response.json({ status: 'pending', upload_id: 'owner' },
        { status: 202, headers: { 'Retry-After': '4' } })
    }
    assert.deepEqual(await uploadDocument(file),
      { status: 'pending', upload_id: 'owner', retryAfter: '4', reused: false })
    assert.equal(posts, 1)
  }
})

test('a transient preflight error never triggers a second request', async () => {
  setStoredToken('original')
  const file = new File([new Uint8Array(256 * 1024)], 'file.txt')
  globalThis.fetch = async (path) => {
    assert.equal(path, '/api/documents/preflight')
    return Response.json({}, { status: 503 })
  }
  await assert.rejects(uploadDocument(file), { status: 503 })
})

test('account change while reading a file cancels digest and upload', async () => {
  setStoredToken('original')
  const bytes = Promise.withResolvers()
  globalThis.fetch = async () => assert.fail('file must not leave the browser')
  const result = uploadDocument({ size: 256 * 1024, name: 'mine.md', arrayBuffer: () => bytes.promise })
  setStoredToken('new')
  bytes.resolve(new ArrayBuffer(256 * 1024))
  await assert.rejects(result, { name: 'AbortError' })
})

test('keyword-only mode cannot fall back to a model endpoint on older servers', async () => {
  setStoredToken('owner')
  const paths = []
  globalThis.fetch = async (path, options) => {
    paths.push(path)
    assert.equal(options.headers.get('Prefer'), null)
    return Response.json({ detail: 'unsupported' }, { status: 404 })
  }
  const file = new File([new Uint8Array(256 * 1024)], 'local.md')
  await assert.rejects(uploadDocument(file, undefined, true), { status: 404 })
  assert.deepEqual(paths, ['/api/documents/keyword/preflight', '/api/documents/keyword'])
})

test('passage queries use private POST bodies and require explicit semantic consent', async () => {
  setStoredToken('owner')
  const sent = []
  globalThis.fetch = async (path, options) => {
    assert.equal(path, '/api/documents/retrieve')
    assert.equal(options.method, 'POST')
    assert.equal(options.headers.get('Authorization'), 'Bearer owner')
    assert.equal(options.cache, 'no-store')
    sent.push(JSON.parse(options.body))
    return Response.json({ hits: [] })
  }
  await retrievePassages('内部编号', undefined)
  await retrievePassages('内部编号', [], 'false')
  await retrievePassages('内部编号', ['A'], true)
  assert.deepEqual(sent, [
    { query: '内部编号', use_semantic: false },
    { query: '内部编号', document_ids: [], use_semantic: false },
    { query: '内部编号', document_ids: ['A'], use_semantic: true },
  ])
})

test('discard a successful JSON body when login, tab storage or search changes during parsing', async () => {
  for (const action of ['login', 'other tab', 'scope']) {
    setStoredToken('owner')
    const body = Promise.withResolvers()
    const started = Promise.withResolvers()
    const controller = new AbortController()
    globalThis.fetch = async () => ({
      ok: true, json() { started.resolve(); return body.promise },
    })
    const request = authJson('/api/documents', '读取失败', { signal: controller.signal })
    await started.promise
    if (action === 'login') setStoredToken('another')
    if (action === 'other tab') store.set('ai_assistant_token', 'another')
    if (action === 'scope') controller.abort()
    body.resolve({ documents: [{ filename: 'private' }] })
    await assert.rejects(request, { name: 'AbortError' })
    assert.equal(getStoredToken(), action === 'scope' ? 'owner' : 'another')
  }
})

test('only a separate rebuild confirmation sends authorization to replace vectors', async () => {
  setStoredToken('owner')
  const calls = []
  globalThis.fetch = async (url, options) => {
    assert.equal(options.headers.get('Authorization'), 'Bearer owner')
    assert.equal(options.method, 'POST')
    assert.equal(url, '/api/documents/a%2Fb/semantic')
    calls.push([options.headers.get('Prefer'), JSON.parse(options.body)])
    return Response.json({ id: 'a/b' })
  }
  for (const replace of [undefined, 'true', true]) {
    await upgradeDocument('a/b', {
      plan_id: 'id', replace_existing: replace, batches: replace === true ? 3 : 1, previous_model: 'local-only',
    })
  }
  const base = { plan_id: 'id', confirmed: true }
  assert.deepEqual(calls, [
    [null, base], [null, base], ['respond-async', { ...base, replace_existing: true }],
  ])
})

test('private search sends no search words in URLs even if the backend does not accept POST', async () => {
  setStoredToken('active')
  const term = '内部项目 A50%_x?流水号=7'
  const paths = []
  globalThis.fetch = async (path, options) => {
    assert.equal(options.method, 'POST')
    assert.equal(options.headers.get('Authorization'), 'Bearer active')
    assert.equal(options.headers.get('Content-Type'), 'application/json')
    assert.equal(options.cache, 'no-store')
    assert.ok(options.signal)
    paths.push([path, JSON.parse(options.body)])
    return Response.json({ detail: 'unsupported' }, { status: 405 })
  }
  await assert.rejects(fetchSessions(' ' + term + ' '), { status: 405 })
  await assert.rejects(searchDocuments(term, 40), { status: 405 })
  await assert.rejects(readChunks('doc/id', 2, 6, term), { status: 405 })
  assert.deepEqual(paths, [
    ['/api/sessions/search', { query: term }],
    ['/api/documents/search', { query: term, offset: 40 }],
    ['/api/documents/doc%2Fid/chunks', { query: term, page: 2, size: 6 }],
  ])
})

test('a late comparison page cannot appear under a new identity', async () => {
  setStoredToken('first-account')
  const pending = Promise.withResolvers()
  const received = Promise.withResolvers()
  globalThis.fetch = async (url, options) => {
    assert.equal(url, '/api/documents/compare')
    assert.equal(options.method, 'POST')
    assert.equal(options.headers.get('Authorization'), 'Bearer first-account')
    assert.equal(options.cache, 'no-store')
    assert.deepEqual(JSON.parse(options.body), {
      document_ids: ['version-a', 'version-b'], include_equal: true, offset: 6, limit: 6,
    })
    return { ok: true, json() { received.resolve(options.signal); return pending.promise } }
  }
  const request = compareDocuments(['version-a', 'version-b'], { offset: 6, includeEqual: true })
  const signal = await received.promise
  setStoredToken('second-account')
  assert.ok(signal.aborted)
  pending.resolve({ rows: [{ left: { content: 'first account only' } }] })
  await assert.rejects(request, { name: 'AbortError' })
})

test('export requests a private attachment for the checked revision and rejects unexpected results', async () => {
  setStoredToken('active')
  let requests = 0
  globalThis.fetch = async (path, options) => {
    assert.equal(path, '/api/sessions/doc%2Fid/export?format=txt&revision=3&include_sources=false')
    assert.equal(options.cache, 'no-store')
    assert.equal(options.headers.get('Authorization'), 'Bearer active')
    requests++
    if (requests === 1) return new Response('导出正文', { headers: { 'Content-Type': 'text/plain; charset=utf-8' } })
    if (requests === 2) return new Response('<html></html>', { headers: { 'Content-Type': 'text/html' } })
    if (requests === 3) return new Response('')
    return Response.json({ detail: '对话已更新' }, { status: 409 })
  }
  const load = () => exportSession('doc/id', 3, 'txt', false)
  assert.equal(await (await load()).text(), '导出正文')
  await assert.rejects(load(), /导出内容无效/)
  await assert.rejects(load(), /导出内容无效/)
  await assert.rejects(load(), { status: 409 })
  await assert.rejects(exportSession('doc/id', 3, 'html'), /请刷新对话信息/)
  await assert.rejects(exportSession('doc/id', undefined, 'txt'), /请刷新对话信息/)
  assert.equal(requests, 4)
})

test('cancelling or switching account while receiving a file cannot finish an old download', async () => {
  for (const action of ['cancel', 'switch', 'other tab', 'same token, new login']) {
    setStoredToken('owner')
    const pending = Promise.withResolvers()
    const received = Promise.withResolvers()
    const controller = new AbortController()
    globalThis.fetch = async (path, options) => {
      assert.equal(path, '/api/sessions/id/export?format=json&revision=9&include_sources=true')
      return { ok: true, blob() { received.resolve(options.signal); return pending.promise } }
    }
    const result = exportSession('id', 9, 'json', true, controller.signal)
    const signal = await received.promise
    if (action === 'cancel') controller.abort()
    if (action === 'switch') setStoredToken('another')
    if (action === 'other tab') store.set('ai_assistant_token', 'new')
    if (action === 'same token, new login') setStoredToken('owner')
    if (action !== 'other tab') assert.ok(signal.aborted)
    pending.resolve(new Blob(['{"messages":[]}'], { type: 'application/json' }))
    await assert.rejects(result, { name: 'AbortError' })
  }
})
