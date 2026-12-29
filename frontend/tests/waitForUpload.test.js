import assert from 'node:assert/strict'
import test from 'node:test'
import { waitForUpload } from '../src/waitForUpload.js'

const parameters = { uploadId: 'identifier', signal: new AbortController().signal }

function clock(check) {
  let now = 0
  const delays = []
  return { delays, check, sleep: async (ms) => { delays.push(ms); now += ms }, now: () => now }
}

test('honors Retry-After and returns the existing document', async () => {
  const doc = { id: 'old', reused: true }
  const replies = [{ status: 'pending', retryAfter: '2' }, { status: 'completed', document: doc }]
  const api = clock(async (id) => {
    assert.equal(id, parameters.uploadId)
    return replies.shift()
  })
  assert.equal(await waitForUpload({ ...parameters, retryAfter: '7' }, api), doc)
  assert.deepEqual(api.delays, [7000, 2000])
})

test('wall-clock and count both cap pending responses', async () => {
  for (const interval of ['1', '0', 'xyz', '60', '999999999999']) {
    const api = clock(async () => ({ status: 'pending', retryAfter: interval }))
    await assert.rejects(waitForUpload({ ...parameters, retryAfter: interval }, api), { resumable: true })
    assert.ok(api.delays.length <= 36)
    assert.ok(api.delays.every((ms) => ms >= 1000))
    assert.ok(api.now() <= 180000)
  }
})

test('a transient outage backs off and recovers, three failures pause', async () => {
  let calls = 0
  const api = clock(async () => {
    if (++calls === 3) return { status: 'completed', document: { id: 'old' } }
    throw new TypeError('disconnected')
  })
  assert.equal((await waitForUpload(parameters, api)).id, 'old')
  assert.deepEqual(api.delays, [5000, 5000, 10000])
  await assert.rejects(waitForUpload(parameters, api), { resumable: true })
  assert.equal(calls, 6)
})

test('no retries after expiry, deletion, authorization failure or invalid data', async () => {
  for (const check of [
    () => ({ status: 'expired' }),
    () => { throw Object.assign(new Error(), { status: 404 }) },
    () => { throw Object.assign(new Error(), { status: 401 }) },
    () => ({ status: 'completed', document: {} }),
  ]) {
    const api = clock(check)
    await assert.rejects(waitForUpload(parameters, api))
    assert.equal(api.delays.length, 1)
  }
})

test('cancels pending timers and ignores late responses', async () => {
  const pending = new AbortController()
  const wait = waitForUpload({ ...parameters, signal: pending.signal })
  pending.abort()
  await assert.rejects(wait, { name: 'AbortError' })

  const active = new AbortController()
  const api = clock(async () => {
    active.abort()
    return { status: 'completed', document: { id: 'late' } }
  })
  await assert.rejects(waitForUpload({ ...parameters, signal: active.signal }, api), { name: 'AbortError' })
})
