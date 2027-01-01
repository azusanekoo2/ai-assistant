import assert from 'node:assert/strict'
import test from 'node:test'
import { streamChat } from '../src/api/chat.js'
import { setStoredToken } from '../src/api/http.js'
import { frameBuffer } from '../src/frameBuffer.js'

let token = ''
Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: {
  getItem: () => token, setItem: (key, value) => { token = value }, removeItem: () => { token = '' },
} })

function wire(text, { split = false, end = true } = {}) {
  setStoredToken('owner')
  let cancelled = 0
  const body = new ReadableStream({
    start(controller) {
      const encoded = new TextEncoder().encode(text)
      if (split) {
        for (const byte of encoded) controller.enqueue(Uint8Array.of(byte))
      } else {
        controller.enqueue(encoded)
      }
      if (end) controller.close()
    },
    cancel() { cancelled++ },
  })
  globalThis.fetch = async (path, options) => {
    assert.equal(path, '/api/chat')
    assert.equal(options.headers.get('Authorization'), 'Bearer owner')
    return new Response(body)
  }
  return { body, cancelled: () => cancelled }
}

test('handles split UTF-8, CRLF, comments and multi-line data without dropping events', async () => {
  const text = [
    ': keep-alive', 'data:{"session":{"id":"first"}}', 'data: {"content":\r\ndata: "换行🚲"}',
    'data: {"tool_event":{"status":"calling"}}', 'data: {"approval_request":{"approval_id":"abc"}}',
    'data: {"approval_result":{"approved":false}}', 'data: {"usage":{"total_tokens":42},"trace":{"mode":"fast"}}',
    'data: {"sources":[{"doc_id":"A"}]}', 'data:[DONE]', '',
  ].join('\r\n\r\n')
  const source = wire(text, { split: true })
  const received = []
  const push = (value) => received.push(value)
  await streamChat({
    message: 'hi', onSession: push, onToolEvent: push, onApprovalRequest: push, onApprovalResult: push,
    onChunk: push, onUsage: push, onTrace: push, onSources: push,
  })
  assert.deepEqual(received, [{ id: 'first' }, '换行🚲', { status: 'calling' }, { approval_id: 'abc' },
    { approved: false }, { mode: 'fast' }, { total_tokens: 42 }, [{ doc_id: 'A' }]])
  assert.equal(source.body.locked, false)
})

test('account switch within a packet discards the rest and cancels the stream', async () => {
  const source = wire('data: {"content":"first"}\n\ndata: {"content":"late"}\n\n', { end: false })
  const received = []
  const response = streamChat({
    message: 'hi', onChunk: (text) => { received.push(text); setStoredToken('another') },
  })
  await assert.rejects(response, { name: 'AbortError' })
  assert.deepEqual(received, ['first'])
  assert.equal(source.cancelled(), 1)
  assert.equal(source.body.locked, false)
})

test('stopping an idle stream releases its reader even without further packets', async () => {
  const source = wire('data: {"content":"start"}\n\n', { end: false })
  const started = Promise.withResolvers()
  const controller = new AbortController()
  const response = streamChat({ message: 'hi', onChunk: started.resolve, signal: controller.signal })
  await started.promise
  controller.abort()
  await assert.rejects(response, { name: 'AbortError' })
  assert.equal(source.body.locked, false)
  assert.equal(source.cancelled(), 1)
})

test('early EOF, provider error and malformed JSON never appear as success', async () => {
  for (const [packet, match] of [
    ['data: {"content":"partial"}\n\n', /提前中断/],
    ['data: {"error":"服务超时"}\n\ndata: [DONE]\n\n', /服务超时/],
    ['data: private-invalid-payload\n\n', /不完整的对话数据/],
  ]) {
    const source = wire(packet)
    await assert.rejects(streamChat({ message: 'hi' }), match)
    assert.equal(source.body.locked, false)
  }
})

test('batched tokens keep order and flush the final partial text on stop', () => {
  const frames = new Map()
  const emitted = []
  let scheduled = 0
  const buffer = frameBuffer((content) => emitted.push(content), (fn) => {
    frames.set(++scheduled, fn)
    return scheduled
  }, (id) => frames.delete(id))
  const tokens = Array.from({ length: 2000 }, (_, i) => '字' + i)
  tokens.forEach(buffer.append)
  assert.equal(scheduled, 1)
  frames.get(1)()
  assert.equal(emitted[0], tokens.join(''))
  buffer.append('尾')
  buffer.append('段')
  buffer.flush()
  buffer.flush()
  assert.equal(frames.size, 0)
  assert.equal(emitted.length, 2)
  assert.equal(emitted[1], '尾段')
})

test('全库问答只提交到独立路径，禁止重定向、冲突范围和失败后改用普通对话', async () => {
  setStoredToken('owner')
  const calls = []
  globalThis.fetch = async (url, options) => {
    calls.push({ url, body: JSON.parse(options.body), redirect: options.redirect })
    return Response.json({ detail: '旧服务' }, { status: 404 })
  }
  const request = { message: '全库问题', mode: 'deep', libraryOnly: true, sessionId: 'abc' }
  await assert.rejects(streamChat({ ...request, documentIds: ['x'] }), /范围不一致/)
  await assert.rejects(streamChat({ ...request, documentFocus: { mode: 'overview' } }), /范围不一致/)
  await assert.rejects(streamChat(request), /旧服务/)
  assert.deepEqual(calls, [{
    url: '/api/chat/library', redirect: 'error', body: { session_id: 'abc', mode: 'deep', message: '全库问题' },
  }])
})
