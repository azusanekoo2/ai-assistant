import assert from 'node:assert/strict'
import test from 'node:test'
import { authFetch, setStoredToken, setUnauthorizedHandler, getStoredToken } from '../src/api/http.js'
import { uploadDocument } from '../src/api/documents.js'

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
