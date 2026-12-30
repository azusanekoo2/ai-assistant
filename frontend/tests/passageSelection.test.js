import test from 'node:test'
import assert from 'node:assert/strict'
import { previewPassages } from '../src/api/documents.js'
import { setStoredToken } from '../src/api/http.js'
import { coverageText, currentScope, scopeLabel, sourceMatch } from '../src/documentScope.js'
import {
  matchesPreview, passageRequest, positionsFromScope, togglePosition, validPassageScope,
} from '../src/passageSelection.js'

const hit = (doc_id, chunk_index) => ({ doc_id, chunk_index, filename: '讲义.md' })
const rows = [hit('b', 7), hit('a', 2), hit('b', 1)]
const focus = (chunk_indices) => ({ mode: 'passages', chunk_indices })
const scope = [
  { id: 'b', filename: '讲义.md', focus: focus([1, 7]) },
  { id: 'a', filename: '讲义.md', focus: focus([2]) },
]
const sources = [rows[2], rows[0], rows[1]].map((item) => ({
  ...item, content: '核对原文', match_mode: 'passages',
}))
const reply = { document_scope: scope, sources }

test('selection carries only filename and position across bookmark pages, never raw notes or text', () => {
  const pick = (prev, item) => togglePosition(prev, item, 2, 3)
  const marked = { ...rows[0], note: '私人信息', content: '原文', id: 'bookmark' }
  const first = pick([], marked)
  assert.deepEqual(first, [rows[0]])
  const second = pick(first, rows[1])
  assert.equal(pick(second, hit('c', 1)), second)
  const full = pick(second, rows[2])
  assert.deepEqual(full, rows)
  assert.equal(pick(full, hit('a', 3)), full)
  assert.deepEqual(pick(full, { ...marked, filename: '已改名' }), rows.slice(1))
  assert.deepEqual(pick(pick(second, rows[0]), hit('c', 1)), [rows[1], hit('c', 1)])
})

test('positions preserve document order, sort within a document and round-trip through saved scope', () => {
  const selected = passageRequest(rows)
  assert.deepEqual(selected, {
    document_ids: ['b', 'a'],
    document_focus: { mode: 'passages', passages: [
      { doc_id: 'b', chunk_index: 1 }, { doc_id: 'b', chunk_index: 7 }, { doc_id: 'a', chunk_index: 2 },
    ] },
  })
  assert.deepEqual(passageRequest(positionsFromScope(scope)), selected)
  assert.deepEqual(positionsFromScope([{ id: 'b', focus: { mode: 'chunk', chunk_index: 2 } }]), [])
  assert.equal(scopeLabel(scope), '已选 3 段 · 2 份资料')
  assert.equal(sourceMatch(sources[0]), '手动选段')
  assert.match(coverageText(scope, 12), /不含私人备注/)
  assert.match(coverageText(scope, 0), /暂不支持/)
  const live = currentScope(scope, [{ id: 'b', filename: '改名.md' }])
  assert.match(scopeLabel(live), /失效/)
  assert.equal(positionsFromScope(live)[0].filename, '改名.md')
})

test('mixed, duplicated and malformed saved selections block sending instead of broadening the scope', () => {
  assert.ok(validPassageScope(scope, 3))
  assert.ok(!validPassageScope(scope, 2))
  assert.ok(!validPassageScope([scope[0], scope[0]], 12))
  for (const f of [undefined, focus([]), focus([0]), focus([1, 1]), focus([4, 1]), focus(['2']), focus([8])]) {
    assert.ok(!validPassageScope([scope[1], { ...scope[0], chunk_count: 7, focus: f }], 12))
  }
})

test('preview must contain every requested passage exactly once in the expected citation order', () => {
  assert.ok(matchesPreview(reply, rows))
  for (const value of [
    {}, { ...reply, sources: sources.slice(1) }, { ...reply, sources: [...sources].reverse() },
    { ...reply, document_scope: scope.slice(1) }, { ...reply, document_scope: [...scope].reverse() },
    { ...reply, sources: sources.map((s) => ({ ...s, match_mode: 'overview' })) },
    { ...reply, sources: sources.map((s) => ({ ...s, filename: '其他' })) },
  ]) assert.equal(matchesPreview(value, rows), false)
})

let token = ''
Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: {
  getItem: () => token, setItem: (_, value) => { token = value }, removeItem: () => { token = '' },
} })

test('preview request is authenticated and carries no note or raw text, including after a late account switch', async () => {
  const signal = setStoredToken('owner')
  globalThis.fetch = async (url, options) => {
    assert.equal(url, '/api/documents/passages/preview')
    assert.equal(options.method, 'POST')
    assert.equal(options.cache, 'no-store')
    assert.equal(options.headers.get('Authorization'), 'Bearer owner')
    assert.deepEqual(JSON.parse(options.body), passageRequest(rows))
    return Response.json(reply)
  }
  const picked = rows.map((s) => ({ ...s, note: '私密', content: '原文', id: 3 }))
  assert.deepEqual(await previewPassages(picked, signal), reply)
  globalThis.fetch = async () => Response.json({ ...reply, sources: sources.slice(1) })
  await assert.rejects(previewPassages(picked, signal), /范围不符/)
  globalThis.fetch = async () => {
    setStoredToken('new')
    return Response.json(reply)
  }
  await assert.rejects(previewPassages(picked, signal), { name: 'AbortError' })
})
