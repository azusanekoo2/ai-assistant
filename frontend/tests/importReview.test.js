import assert from 'node:assert/strict'
import { setImmediate } from 'node:timers/promises'
import test from 'node:test'
import { inspectImport, confirmImport } from '../src/api/documents.js'
import { setStoredToken } from '../src/api/http.js'
import { inspectFiles, summarizeReview, validReview } from '../src/importReview.js'
import { createUploadQueue } from '../src/uploadQueue.js'

const file = (name) => new File(['条款内容'], name, { type: 'text/plain' })
const preview = (key = '1', warnings = []) => ({
  format: 'UTF-8', characters: 50, index_characters: 50, chunk_count: 1,
  warnings, group: key.repeat(64), model: 'fixture',
  samples: [{ chunk_index: 1, content: '条款内容' }],
  options: {
    keyword: { status: 'new', batches: 0, plan_id: 'a'.repeat(64) },
    hybrid: { status: 'new', batches: 1, plan_id: 'b'.repeat(64) },
  },
})
const result = (id, key, warnings) => ({ id, file: file(id + '.txt'), data: preview(key, warnings) })
const selection = (rows, picked = new Map(), mode = 'hybrid') => summarizeReview(rows, mode, picked)

test('only one file per ordered-content group, with explicit replacement and opt-in for warnings', () => {
  const rows = [result(0, '1'), result(1, '2'), result(2, '1'), result(3, '3', ['检查编码'])]
  const batch = selection(rows)
  assert.deepEqual(batch.items.map((item) => item.file.name), ['0.txt', '1.txt'])
  assert.equal(batch.batches, 2)
  assert.equal(batch.chunks, 2)
  assert.equal(batch.entries[2].duplicateOf, 0)
  assert.equal(batch.entries[3].checked, false)
  assert.deepEqual(batch.models, ['fixture'])
  const chosen = new Map(rows.map((r) => [r.data.group, r.id]))
  chosen.set(rows[1].data.group, null)
  const revised = selection(rows, chosen, 'keyword')
  assert.deepEqual(revised.items.map((item) => item.file.name), ['2.txt', '3.txt'])
  assert.equal(revised.batches, 0)
  assert.deepEqual(revised.models, [])
  assert.deepEqual(Object.keys(revised.items[0]), ['file', 'mode', 'plan_id', 'batches'])
  assert.equal(revised.items[0].plan_id, 'a'.repeat(64))
})

test('a newer completed or pending index blocks all copies in the batch only in its mode', () => {
  const rows = [result(0, '1'), result(1, '2'), result(2, '1'), result(3, '3')]
  rows[2].data.options.hybrid = { status: 'completed', filename: 'existing.md', id: 'saved' }
  rows[1].data.options.hybrid = { status: 'pending' }
  rows[3].data.options.hybrid = { status: 'unavailable' }
  const batch = selection(rows)
  assert.equal(batch.entries[0].option.filename, 'existing.md')
  assert.equal(batch.items.length, 0)
  assert.equal(selection(rows, new Map(), 'keyword').items.length, 3)
})

test('malformed or incomplete file plans do not allow confirmation', () => {
  const data = preview()
  assert.ok(validReview(data))
  for (const value of [
    {}, { ...data, chunk_count: 0 }, { ...data, group: '' }, { ...data, warnings: {} },
    { ...data, samples: [] }, { ...data, samples: [{ content: 'a', chunk_index: 4 }] },
    { ...data, options: { ...data.options, hybrid: data.options.keyword } },
    { ...data, options: { ...data.options, hybrid: { status: 'new', batches: 1, plan_id: 'bad' } } },
  ]) assert.equal(validReview(value), false)
})

test('inspection runs two at a time and validates local files before HTTP', async () => {
  const work = []
  const results = []
  const inspect = (file) => {
    const task = Promise.withResolvers()
    work.push({ file, ...task })
    return task.promise
  }
  const files = [file('bad.exe'), file('a.md'), new File([], 'empty.txt'), file('b.md'), file('c.md')]
  const done = inspectFiles(files, new AbortController().signal, (item) => results.push(item), { inspect })
  assert.deepEqual(work.map((r) => r.file.name), ['a.md', 'b.md'])
  work[1].reject(new TypeError('network'))
  await setImmediate()
  assert.equal(work[2].file.name, 'c.md')
  work[0].resolve({})
  work[2].resolve(preview('c'))
  await done
  results.sort((a, b) => a.id - b.id)
  assert.match(results[0].error, /仅支持/)
  assert.match(results[1].error, /不完整/)
  assert.match(results[2].error, /为空/)
  assert.match(results[3].error, /网络中断/)
  assert.equal(selection(results).failed, 4)
  assert.equal(selection(results).items[0].file.name, 'c.md')
})

test('closing inspection cancels queued work and ignores both late successes and errors', async () => {
  const controller = new AbortController()
  const work = []
  const done = inspectFiles([file('a.txt'), file('b.txt'), file('c.txt')], controller.signal, assert.fail, { inspect: () => {
    const task = Promise.withResolvers()
    work.push(task)
    return task.promise
  } })
  controller.abort()
  work[0].resolve(preview())
  work[1].reject(new Error('late'))
  await done
  assert.equal(work.length, 2)
})

test('a reviewed file cannot be replayed after failed submission or fall back to direct upload', async () => {
  let jobs = []
  let confirmations = 0
  const queue = createUploadQueue((next) => { jobs = next }, assert.fail, {
    upload: assert.fail,
    confirm: async (original, plan) => {
      assert.equal(original.name, '0.txt')
      assert.equal(plan.plan_id, 'b'.repeat(64))
      confirmations++
      throw Object.assign(new Error('文件或导入配置已变化'), { status: 409 })
    },
  })
  queue.addReviewed(selection([result(0)]).items)
  await setImmediate()
  assert.equal(jobs[0].state, 'error')
  assert.equal(jobs[0].canRetry, false)
  assert.equal(jobs[0].file, undefined)
  assert.equal(jobs[0].plan, undefined)
  queue.retry(jobs[0].id)
  await setImmediate()
  assert.equal(confirmations, 1)
})

test('receipt retry checks progress only, with no second confirmed POST', async () => {
  let jobs = []
  let confirmations = 0
  let polls = 0
  const documents = []
  const queue = createUploadQueue((next) => { jobs = next }, (doc) => documents.push(doc), {
    upload: assert.fail,
    confirm: async () => {
      confirmations++
      return { status: 'pending', upload_id: 'task' }
    },
    follow: async ({ uploadId }) => {
      assert.equal(uploadId, 'task')
      polls++
      if (polls === 1) throw Object.assign(new Error('network'), { resumable: true })
      return { id: 'ok' }
    },
  })
  queue.addReviewed(selection([result(0)]).items)
  await setImmediate()
  assert.equal(jobs[0].resumable, true)
  queue.retry(jobs[0].id)
  await setImmediate()
  assert.equal(confirmations, 1)
  assert.equal(polls, 2)
  assert.equal(documents[0].id, 'ok')
})

let token = ''
Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: {
  getItem: () => token, setItem: (_, value) => { token = value }, removeItem: () => { token = '' },
} })

test('inspection and confirmation use dedicated multipart POSTs with no downgrade to unguarded endpoints', async () => {
  const signal = setStoredToken('owner')
  const seen = []
  const original = file('资料.md')
  const plan = { ...preview().options.hybrid, batches: 2, mode: 'hybrid' }
  globalThis.fetch = async (url, options) => {
    assert.equal(options.method, 'POST')
    assert.equal(options.cache, 'no-store')
    assert.equal(options.headers.get('Authorization'), 'Bearer owner')
    assert.equal(options.body.get('file').name, original.name)
    assert.equal(options.headers.get('Content-Type'), null)
    seen.push(url)
    if (url.endsWith('/inspect')) {
      assert.deepEqual([...options.body.keys()], ['file'])
      return Response.json(preview())
    }
    assert.equal(options.body.get('confirmed'), 'true')
    assert.equal(options.body.get('mode'), 'hybrid')
    assert.equal(options.body.get('plan_id'), plan.plan_id)
    assert.equal(options.headers.get('Prefer'), 'respond-async')
    return Response.json({ detail: '未升级' }, { status: 404 })
  }
  assert.deepEqual(await inspectImport(original, signal), preview())
  await assert.rejects(confirmImport(original, plan, signal), { status: 404 })
  await assert.rejects(confirmImport(original, { ...plan, mode: 'other' }, signal), /检查/)
  setStoredToken('other')
  await assert.rejects(confirmImport(original, plan, signal), { name: 'AbortError' })
  assert.deepEqual(seen, ['/api/documents/import/inspect', '/api/documents/import/confirm'])
})
