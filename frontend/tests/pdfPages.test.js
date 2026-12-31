import test from 'node:test'
import assert from 'node:assert/strict'
import { pdfPages, pdfSuffix, pdfDestination } from '../src/pdfPages.js'
import { locatePdfPage } from '../src/api/documents.js'
import { setStoredToken } from '../src/api/http.js'

let token
Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: {
  getItem: () => token, setItem: (_, value) => { token = value },
} })

test('PDF pages only compress continuous runs and preserve gaps', () => {
  assert.equal(pdfPages([1, 3, 4, 5, 8, 10, 11]), 'PDF 第 1、3–5、8、10–11 页')
  assert.equal(pdfPages([17]), 'PDF 第 17 页')
  assert.equal(pdfSuffix({ pdf_pages: [2, 4] }), ' · PDF 第 2、4 页')
  assert.equal(pdfSuffix({ filename: 'old.pdf' }), '')
  for (const invalid of [null, 1, [], '2', [true], ['2'], [1.2], [1, 1], [2, 1], [0], [-1], [2147483648]]) {
    assert.equal(pdfPages(invalid), '')
  }
})

test('blank pages are distinguished from stale or out-of-range positions', () => {
  const base = { page: 2, page_count: 8, first_chunk: 3, last_chunk: 4 }
  const check = (extra) => pdfDestination({ ...base, ...extra }, 2, 8, 10)
  assert.equal(check({}), 3)
  assert.equal(check({ first_chunk: null, last_chunk: null }), null)
  for (const invalid of [
    { page: 1 }, { page_count: 7 }, { first_chunk: null }, { first_chunk: 0 }, { first_chunk: '1' },
    { first_chunk: 1.5 }, { last_chunk: 2 }, { last_chunk: null }, { last_chunk: 11 },
  ]) assert.equal(check(invalid), undefined)
})

test('page navigation uses a scoped read without query strings, credentials in URL or client caching', async () => {
  setStoredToken('reader')
  const result = { page: 10, page_count: 10, first_chunk: 7, last_chunk: 7 }
  globalThis.fetch = async (url, options) => {
    assert.equal(url, '/api/documents/d%2Fid/pdf-pages/10')
    assert.equal(options.method || 'GET', 'GET')
    assert.equal(options.headers.get('Authorization'), 'Bearer reader')
    assert.equal(options.cache, 'no-store')
    return Response.json(result)
  }
  assert.deepEqual(await locatePdfPage('d/id', 10, new AbortController().signal), result)
})

test('logout cancels outstanding page lookups even if an old response finishes late', async () => {
  setStoredToken('first')
  const deferred = Promise.withResolvers()
  globalThis.fetch = () => deferred.promise
  const request = locatePdfPage('old', 3, new AbortController().signal)
  setStoredToken('next')
  deferred.resolve(Response.json({ page: 3, first_chunk: 2, last_chunk: 2 }))
  await assert.rejects(request, { name: 'AbortError' })
})
