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

test('reload restores each subscription once, reports progress, and never stores a file', async () => {
  const waits = []
  const { queue, jobs, docs } = fixture(() => assert.fail('unexpected POST'), (options) => {
    const task = Promise.withResolvers()
    waits.push({ options, task })
    return task.promise
  })
  const active = { upload_id: 'a', filename: 'first.txt', processed_chunks: 32, total_chunks: 93 }
  queue.restore([active, active, { ...active, upload_id: 'b' }])
  queue.restore([active])
  assert.equal(waits.length, 2)
  assert.equal(jobs()[0].completed, 32)
  assert.equal(jobs()[0].state, 'processing')
  waits[0].options.onProgress({ processed_chunks: 64, total_chunks: 93 })
  assert.equal(jobs()[0].completed, 64)
  assert.equal(jobs()[0].total, 93)
  assert.ok(!('uploadId' in jobs()[0]) && !('file' in jobs()[0]))
  waits[0].task.resolve({ id: 'done', reused: true })
  waits[1].task.reject(new Error('expired'))
  await setImmediate()
  assert.equal(docs[0].reused, false)
  assert.equal(jobs()[1].canRetry, false)
  assert.equal(jobs()[1].state, 'error')
})

test('late progress after pausing cannot update a restored job', async () => {
  const started = Promise.withResolvers()
  const result = Promise.withResolvers()
  const { queue, jobs, docs } = fixture(() => assert.fail('unexpected POST'), (options) => {
    started.resolve(options)
    return result.promise
  })
  queue.restore([{ upload_id: 'one', filename: 'a.txt', processed_chunks: 2, total_chunks: 16 }])
  const previous = await started.promise
  queue.pause(1)
  previous.onProgress({ processed_chunks: 8, total_chunks: 16 })
  assert.equal(jobs()[0].completed, 2)
  result.resolve({ id: 'late' })
  await setImmediate()
  assert.equal(docs.length, 0)
})

test('files retain chosen keyword mode through retries and queue delays', async () => {
  const calls = []
  const { queue, jobs } = fixture(async (file, signal, keywordOnly) => {
    calls.push([file.name, keywordOnly])
    if (file.name === 'a.txt' && calls.length === 1) throw new Error('unavailable')
    return { id: file.name }
  })
  queue.add([file('a'), file('b'), file('c')], true)
  queue.add([file('d')])
  await setImmediate()
  assert.equal(jobs()[0].keywordOnly, true)
  queue.retry(1)
  await setImmediate()
  assert.deepEqual(calls, [['a.txt', true], ['b.txt', true], ['c.txt', true], ['d.txt', false], ['a.txt', true]])
})

test('one confirmed upgrade, no duplicate POST or automatic upgrade after losing status', async () => {
  const doc = { id: 'a', filename: 'reference.txt' }
  const plan = { plan_id: 'plan' }
  const waits = []
  const docs = []
  let posts = 0
  let jobs
  const queue = createUploadQueue((next) => { jobs = next }, (doc) => docs.push(doc), {
    upload: () => assert.fail('not a file'),
    upgrade: async (id, confirmation) => {
      assert.equal(id, 'a')
      assert.equal(confirmation.plan_id, plan.plan_id)
      posts++
      return { status: 'pending', upload_id: 'task', reused: false }
    },
    follow: async (options) => {
      const task = Promise.withResolvers()
      waits.push({ ...options, task })
      return task.promise
    },
  })
  queue.enableSemantic(doc, plan)
  queue.enableSemantic(doc, plan)
  await setImmediate()
  assert.equal(posts, 1)
  assert.equal(jobs[0].upgradeId, doc.id)
  queue.pause(1)
  queue.enableSemantic(doc, plan)
  queue.retry(1)
  assert.equal(waits.length, 2)
  waits[0].task.resolve({ id: 'late' })
  waits[1].task.reject(new Error('expired'))
  await setImmediate()
  assert.equal(jobs[0].canRetry, false)
  queue.retry(1)
  assert.equal(posts, 1)
  assert.equal(docs.length, 0)
  queue.enableSemantic(doc, plan)
  await setImmediate()
  assert.equal(posts, 2)
  assert.equal(jobs.length, 1)
  queue.removed(doc.id, true)
  assert.ok(waits[2].signal.aborted)
  waits[2].task.resolve(doc)
  await setImmediate()
  assert.equal(docs.length, 0)
  assert.equal(jobs.length, 0)
})

test('暂停拦截后续文件和确认过的索引，查询回执继续。恢复仍然最多两项，确认过的提交只发一次', async () => {
  const posts = []
  const polls = []
  const docs = []
  const tasks = []
  let jobs = []
  function record(name) {
    const task = Promise.withResolvers()
    tasks.push(task)
    posts.push(name)
    return task.promise
  }
  const queue = createUploadQueue((next) => { jobs = next }, (doc) => docs.push(doc), {
    upload: (f) => record(f.name),
    confirm: (f, plan) => record([f.name, plan.mode, plan.batches]),
    upgrade: (id) => record(id),
    follow: async ({ uploadId }) => { polls.push(uploadId); return { id: 'server' } },
  })
  queue.add([file('first'), file('second'), file('third')])
  queue.holdSubmissions()
  queue.addReviewed([{ file: file('checked'), mode: 'hybrid', plan_id: 'one', batches: 4 }])
  queue.enableSemantic({ id: 'upgrade', filename: 'old.txt' }, { confirmed: true })
  queue.restore([{ upload_id: 'receipt', filename: 'on-server.txt' }])
  assert.deepEqual(posts, ['first.txt', 'second.txt'])
  assert.deepEqual(jobs.map((j) => j.held), [false, false, true, true, true, false])
  assert.ok(jobs.at(-1).resumable)
  tasks[0].resolve({ id: 'first' })
  await setImmediate()
  assert.deepEqual(polls, ['receipt'])
  assert.deepEqual(docs.map((doc) => doc.id), ['first', 'server'])
  tasks[1].resolve({ id: 'second' })
  await setImmediate()
  assert.equal(posts.length, 2)
  queue.resumeSubmissions()
  assert.deepEqual(posts.slice(2), ['third.txt', ['checked.txt', 'hybrid', 4]])
  assert.ok(!jobs.some((j) => j.held))
  queue.cancelHeld([3, 4, 5])
  tasks[2].resolve({ id: 'third' })
  await setImmediate()
  assert.equal(posts[4], 'upgrade')
  tasks[3].reject(new TypeError('offline'))
  tasks[4].resolve({ id: 'upgrade' })
  await setImmediate()
  queue.retry(4)
  assert.deepEqual(jobs.map((j) => j.state), ['done', 'done', 'done', 'error', 'done', 'done'])
  assert.equal(posts.length, 5)
  assert.ok(jobs.every((j) => !('plan' in j || 'file' in j || 'uploadId' in j)))
})

test('取消只处理已核实暂停的本地项，保留新加入的任务、错误、活动提交和恢复的回执', async () => {
  const starts = []
  const queries = []
  const { queue, jobs } = fixture((f, signal) => {
    const task = Promise.withResolvers()
    starts.push({ f, signal, task })
    return task.promise
  }, async ({ uploadId }) => {
    queries.push(uploadId)
    return { id: 'server' }
  })
  queue.add([file('1'), file('2'), file('3'), file('4'), { name: 'bad.png', size: 1 }])
  queue.restore([{ upload_id: 'renew', filename: 'accepted.txt' }])
  queue.holdSubmissions()
  const first = jobs().map((j) => j.id)
  queue.add([file('later')])
  queue.cancelHeld(first)
  assert.deepEqual(jobs().map((j) => j.id), [1, 2, 5, 6, 7])
  assert.equal(jobs().at(-1).held, true)
  assert.equal(starts.length, 2)
  assert.ok(starts.every(({ signal }) => !signal.aborted))
  queue.pause(6)
  assert.equal(jobs().find((j) => j.id === 6).state, 'error')
  assert.equal(jobs().find((j) => j.id === 6).resumable, true)
  starts[0].task.resolve({ id: '1' })
  await setImmediate()
  assert.deepEqual(queries, [])
  queue.retry(6)
  await setImmediate()
  assert.deepEqual(queries, ['renew'])
  queue.cancelHeld([7])
  queue.add([file('fresh')])
  assert.deepEqual(starts.map(({ f }) => f.name), ['1.txt', '2.txt', 'fresh.txt'])
  queue.clear()
  assert.ok(starts.slice(1).every(({ signal }) => signal.aborted))
})

test('批量关闭仅清除指定复用提示，已入库、等待和失败的项目保持原状', async () => {
  let count = 0
  const { queue, jobs, docs } = fixture(async (f) => {
    count++
    if (f.name.startsWith('hold')) return new Promise(() => {})
    return { id: f.name, reused: f.name.startsWith('dup'), filename: 'original.txt' }
  })
  queue.add(['dup1', 'fresh', 'dup2', 'dup3', 'hold1', 'hold2', 'pending'].map(file)
    .concat({ name: 'invalid.bad', size: 1 }))
  await setImmediate()
  assert.equal(count, 6)
  assert.equal(jobs()[0].docId, 'dup1.txt')
  queue.dismissReused([1, 2, 3, 5, 6, 7, 8])
  assert.deepEqual(jobs().map((j) => j.state), ['done', 'reused', 'uploading', 'uploading', 'queued', 'error'])
  assert.equal(jobs()[1].docId, 'dup3.txt')
  assert.equal(docs.length, 4)
  queue.holdSubmissions()
  queue.clear()
  queue.add([file('new-owner')])
  await setImmediate()
  assert.equal(jobs().length, 1)
  assert.equal(jobs()[0].state, 'done')
  assert.equal(count, 7)
})
