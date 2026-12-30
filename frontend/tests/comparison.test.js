import test from 'node:test'
import assert from 'node:assert/strict'
import { changedSpan, reverseComparison } from '../src/comparison.js'

test('compare Chinese characters and emojis without losing any source text or splitting surrogate pairs', () => {
  assert.deepEqual(changedSpan('每周三 🟢 核查', '每周三 🔴 核查'), ['每周三 ', '🟢', ' 核查'])
  assert.deepEqual(changedSpan('审批 30 天', '审批 3 天'), ['审批 3', '0', ' 天'])
  assert.deepEqual(changedSpan('前后', '前中后'), ['前', '', '后'])
  for (const text of ['A'.repeat(500), '甲🙂\n🟣乙', '字字字字', '', '<test> & "hello"']) {
    for (const other of [text, '字字', '', '🙂', text + text]) {
      assert.equal(changedSpan(text, other).join(''), text)
    }
  }
})

test('swap direction keeps row order, original indices and paging and is reversible', () => {
  const source = {
    left: { id: 'A' }, right: { id: 'B' },
    counts: { equal: 2, added: 3, removed: 1, changed: 4 }, total: 8, offset: 6,
    rows: [
      { kind: 'added', left: null, right: { chunk_index: 8, content: '新增' } },
      { kind: 'changed', left: { chunk_index: 7 }, right: { chunk_index: 9 } },
    ],
  }
  const result = reverseComparison(source)
  assert.equal(result.left.id, 'B')
  assert.equal(result.counts.removed, 3)
  assert.equal(result.rows[0].kind, 'removed')
  assert.equal(result.rows[0].left.content, '新增')
  assert.equal(result.rows[1].left.chunk_index, 9)
  assert.equal(result.offset, 6)
  assert.deepEqual(reverseComparison(result), source)
  assert.equal(source.rows[0].left, null)
})
