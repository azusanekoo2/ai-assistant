import test from 'node:test'
import assert from 'node:assert/strict'
import { setStoredToken } from '../src/api/http.js'
import { uploadDocument, uploadKind } from '../src/api/documents.js'

let token
Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: {
  getItem: () => token, setItem: (_, value) => { token = value },
} })

const inputs = [
  [[], 'text'],
  [[0xff], 'text'],
  [[0xef, 0xbb, 0xbf], 'text'],
  [[0x41, 0xff, 0xfe], 'text'],
  [[0xff, 0xfe, 0x41, 0], 'utf16'],
  [[0xfe, 0xff, 0, 0x41], 'utf16'],
  [[0xff, 0xfe, 0, 0], 'utf32'],
  [[0, 0, 0xfe, 0xff], 'utf32'],
]

test('wide text has its own preflight key, with the long BOM tested first', () => {
  for (const [prefix, kind] of inputs) {
    const buf = new Uint8Array(prefix).buffer
    assert.equal(uploadKind('sample.txt', buf), kind)
    assert.equal(uploadKind('sample.MD', buf), kind)
    assert.equal(uploadKind('sample.PdF', buf), 'pdf')
  }
})

test('preflight sends only the actual kind and digest and never the name', async () => {
  setStoredToken('owner')
  for (const [prefix, kind] of inputs) {
    const file = new File([new Uint8Array(prefix), new Uint8Array(262144)], '笔记.md')
    const existing = { id: 'reused', filename: '原文.txt' }
    globalThis.fetch = async (url, options) => {
      assert.equal(url, '/api/documents/keyword/preflight')
      const body = JSON.parse(options.body)
      assert.deepEqual(Object.keys(body).sort(), ['kind', 'sha256', 'size'])
      assert.equal(body.kind, kind)
      assert.equal(body.size, file.size)
      assert.match(body.sha256, /^[0-9a-f]{64}$/)
      return Response.json({ status: 'completed', document: existing })
    }
    assert.deepEqual(await uploadDocument(file, undefined, true), existing)
  }
})

test('servers without the new kinds cannot silently retry with a regular upload', async () => {
  setStoredToken('owner')
  for (const [prefix, kind] of inputs.filter(([, kind]) => kind !== 'text')) {
    const file = new File([new Uint8Array(prefix), new Uint8Array(262144)], 'wide.txt')
    let hits = 0
    globalThis.fetch = async (url, options) => {
      hits++
      assert.equal(url, '/api/documents/preflight')
      assert.equal(JSON.parse(options.body).kind, kind)
      return Response.json({}, { status: 422 })
    }
    await assert.rejects(uploadDocument(file), /更新服务或另存为 UTF-8/)
    assert.equal(hits, 1)
  }
})
