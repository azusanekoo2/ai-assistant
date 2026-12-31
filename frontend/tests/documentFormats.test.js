import test from 'node:test'
import assert from 'node:assert/strict'
import { setImmediate } from 'node:timers/promises'
import { setStoredToken } from '../src/api/http.js'
import { uploadDocument, uploadKind } from '../src/api/documents.js'
import { basicFormats, invalidReason, wordFormats } from '../src/documentFormats.js'
import { inspectFiles } from '../src/importReview.js'
import { createUploadQueue } from '../src/uploadQueue.js'

let token
Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: {
  getItem: () => token, setItem: (_, value) => { token = value },
} })

test('Word selection, queue and preview all require current backend support', async () => {
  const file = new File(['example'], '新书.DoCx')
  assert.ok(!basicFormats.accept.includes('.docx'))
  assert.ok(wordFormats.accept.includes('.docx'))
  assert.match(invalidReason(file), /未启用 DOCX/)
  assert.equal(invalidReason(file, wordFormats), '')
  assert.match(invalidReason(new File(['content'], 'legacy.docm'), wordFormats), /另存/)
  assert.match(invalidReason(new File(['content'], 'legacy.doc'), wordFormats), /另存/)
  assert.match(invalidReason(new File(['content'], 'fake.docx.zip'), wordFormats), /仅支持/)
  let jobs
  const uploaded = []
  const queue = createUploadQueue((entries) => { jobs = entries }, () => {}, {
    upload: async (item, _, keywordOnly) => {
      uploaded.push([item.name, keywordOnly])
      return { id: 'doc', filename: item.name }
    },
  })
  queue.add([file], true, basicFormats)
  assert.equal(jobs[0].state, 'error')
  assert.equal(jobs[0].canRetry, false)
  assert.deepEqual(uploaded, [])
  const results = []
  await inspectFiles([file], new AbortController().signal, (r) => results.push(r),
    { inspect: assert.fail, formats: basicFormats })
  assert.match(results[0].error, /未启用 DOCX/)
  queue.add([file], true, wordFormats)
  await setImmediate()
  assert.deepEqual(uploaded, [['新书.DoCx', true]])
  assert.equal(jobs.at(-1).state, 'done')
})

test('DOCX has an independent preflight kind even if content starts like a text BOM', async () => {
  setStoredToken('first')
  const bytes = new Uint8Array([255, 254, 0, 0])
  const file = new File([bytes, new Uint8Array(270000)], 'private.DOCX')
  assert.equal(uploadKind(file.name, bytes.buffer), 'docx')
  let requests = 0
  globalThis.fetch = async (url, options) => {
    requests++
    assert.equal(url, '/api/documents/keyword/preflight')
    const body = JSON.parse(options.body)
    assert.deepEqual(Object.keys(body).sort(), ['kind', 'sha256', 'size'])
    assert.equal(body.kind, 'docx')
    assert.equal(body.size, file.size)
    assert.match(body.sha256, /^[a-f0-9]{64}$/)
    if (requests === 1) return Response.json({ status: 'completed', document: { id: 'same' } })
    return Response.json({}, { status: 422 })
  }
  assert.deepEqual(await uploadDocument(file, undefined, true), { id: 'same' })
  await assert.rejects(uploadDocument(file, undefined, true), /不支持 DOCX/)
  assert.equal(requests, 2)
})
