import assert from 'node:assert/strict'
import test from 'node:test'
import { setImmediate } from 'node:timers/promises'
import { createUploadQueue } from '../src/uploadQueue.js'

const file = (name) => ({ name: name + '.txt', size: 200 })
const conflict = Object.assign(new Error('duplicate'), { uploadId: 'task', retryAfter: '5' })

function fixture(upload, follow) {
  const docs = []
  let jobs = []
  const queue = createUploadQueue((next) => { jobs = next }, (doc) => docs.push(doc), { upload, follow })
  return { queue, docs, jobs: () => jobs }
}

test('two uploads at most, failed file does not block other uploads', async () => {
  const starts = []
  const { queue, jobs, docs } = fixture(async (f) => {
    const task = Promise.withResolvers()
    starts.push(task)
    await task.promise
    return { id: f.name }
  })
  queue.add([file('a'), file('b'), file('c')])
  assert.deepEqual(jobs().map((j) => j.state), ['uploading', 'uploading', 'queued'])
  starts[0].reject(new Error('failed'))
  await setImmediate()
  assert.equal(starts.length, 3)
  starts[1].resolve()
  starts[2].resolve()
  await setImmediate()
  assert.equal(docs.length, 2)
  assert.deepEqual(jobs().map((j) => j.state), ['error', 'done', 'done'])
  assert.equal(jobs()[0].canRetry, true)
  assert.equal(jobs()[1].canRetry, false)
})

test('resume after pause uses GET alone and ignores previous responses', async () => {
  let posts = 0
  const waits = []
  const { queue, jobs, docs } = fixture(async () => { posts++; throw conflict }, (options) => {
    const task = Promise.withResolvers()
    waits.push({ task, options })
    return task.promise
  })
  queue.add([file('a')])
  await setImmediate()
  assert.equal(jobs()[0].state, 'waiting')
  queue.pause(1)
  assert.equal(waits[0].options.signal.aborted, true)
  assert.equal(jobs()[0].resumable, true)
  queue.retry(1)
  assert.equal(waits[1].options.uploadId, 'task')
  assert.equal(waits[1].options.retryAfter, 0)
  waits[0].task.resolve({ id: 'late' })
  waits[1].task.resolve({ id: 'existing', filename: 'old', reused: true })
  await setImmediate()
  assert.equal(posts, 1)
  assert.deepEqual(docs.map((doc) => doc.id), ['existing'])
  assert.equal(jobs()[0].state, 'reused')
  queue.removed('existing')
  assert.deepEqual(jobs(), [])
})

test('expiry permits only manual re-upload, paused network failures resume status', async () => {
  let posts = 0
  let polls = 0
  const { queue, jobs } = fixture(async () => { posts++; throw conflict }, async () => {
    if (++polls === 1) throw Object.assign(new Error('offline'), { resumable: true })
    throw new Error('expired')
  })
  queue.add([file('a')])
  await setImmediate()
  assert.equal(jobs()[0].resumable, true)
  queue.retry(1)
  await setImmediate()
  assert.equal(jobs()[0].resumable, false)
  assert.equal(posts, 1)
  queue.retry(1)
  await setImmediate()
  assert.equal(posts, 2)
})

test('cleanup aborts requests and never starts files queued by the old user', async () => {
  const requests = []
  const { queue, docs } = fixture(async (f, signal) => {
    const task = Promise.withResolvers()
    requests.push({ task, signal })
    await task.promise
    return { id: f.name }
  })
  queue.add([file('a'), file('b'), file('c')])
  queue.clear()
  requests.forEach(({ task, signal }) => {
    assert.ok(signal.aborted)
    task.resolve()
  })
  await setImmediate()
  assert.equal(requests.length, 2)
  assert.deepEqual(docs, [])
})

test('invalid files are rejected before sending and never held for retry', () => {
  const { queue, jobs } = fixture(() => assert.fail('unexpected POST'))
  queue.add([{ name: 'image.png', size: 20 }, { name: 'empty.md', size: 0 }, { name: 'big.pdf', size: 10485761 }])
  assert.ok(jobs().every((j) => j.state === 'error' && !j.canRetry))
})
