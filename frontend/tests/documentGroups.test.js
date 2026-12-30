import assert from 'node:assert/strict'
import test from 'node:test'
import { createGroup, deleteGroup, listGroups, loadGroup, updateGroup } from '../src/api/documentGroups.js'
import { setStoredToken } from '../src/api/http.js'

let current = ''
Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: {
  getItem: () => current, setItem: (_, value) => { current = value }, removeItem: () => { current = '' },
} })

const group = { id: 'A/B', name: '只在本机显示', revision: 3, documents: [{ id: 'file', filename: 'file.md' }] }

test('group operations send only IDs and explicit revisions through the current account', async () => {
  setStoredToken('owner')
  const calls = []
  globalThis.fetch = async (url, options) => {
    assert.equal(options.headers.get('Authorization'), 'Bearer owner')
    assert.equal(options.cache, 'no-store')
    assert.ok(options.signal)
    calls.push([options.method, url, options.body && JSON.parse(options.body)])
    return Response.json({})
  }
  const { signal } = new AbortController()
  await listGroups(signal)
  await createGroup('常用', ['x', 'y'], signal)
  await loadGroup(group, signal)
  await updateGroup(group, { name: '更新名称', revision: 999 }, signal)
  await updateGroup(group, { ids: ['y'] }, signal)
  await deleteGroup(group, signal)
  const path = '/api/document-groups'
  const item = path + '/A%2FB'
  assert.deepEqual(calls, [
    ['GET', path, undefined],
    ['POST', path, { name: '常用', document_ids: ['x', 'y'] }],
    ['GET', item + '?revision=3', undefined],
    ['PATCH', item, { revision: 3, name: '更新名称' }],
    ['PATCH', item, { revision: 3, document_ids: ['y'] }],
    ['DELETE', item + '?revision=3', undefined],
  ])
})

test('cancelling before group changes prevents writes, and old revisions are never retried', async () => {
  setStoredToken('owner')
  let calls = 0
  globalThis.fetch = async () => {
    calls++
    return Response.json({ detail: '资料组已变化' }, { status: 409 })
  }
  const controller = new AbortController()
  controller.abort()
  await assert.rejects(deleteGroup(group, controller.signal), { name: 'AbortError' })
  assert.equal(calls, 0)
  await assert.rejects(updateGroup(group, { ids: ['y'] }, new AbortController().signal), { status: 409 })
  assert.equal(calls, 1)
})
