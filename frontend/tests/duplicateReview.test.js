import assert from 'node:assert/strict'
import test from 'node:test'
import { duplicatePages, duplicateRows } from '../src/duplicatePages.js'

const groupRows = (groups, documents) => duplicateRows(duplicatePages(groups, 10)[0], documents, true)

const docs = ['one', 'two', 'three', 'four', 'extra'].map((id) => ({ id, filename: id + '.md' }))

test('document groups use current metadata with stable group ordering', () => {
  const { results, total, outdated } = groupRows([['four', 'one'], ['three', 'two']], docs)
  assert.equal(total, 2)
  assert.equal(outdated, false)
  assert.deepEqual(results.map((d) => [d.filename, d.group, d.groupSize]), [
    ['four.md', 1, 2], ['one.md', 1, null], ['three.md', 2, 2], ['two.md', 2, null],
  ])
  assert.ok(docs.every((doc) => !('group' in doc)))
})

test('never shows deleted or unknown items and removes singleton groups', () => {
  const { results, total, outdated } = groupRows([['extra', 'deleted'], ['four', 'unknown', 'three']], docs)
  assert.equal(total, 1)
  assert.equal(outdated, true)
  assert.deepEqual(results.map((d) => d.id), ['four', 'three'])
  assert.equal(results[0].groupSize, 2)
  assert.equal(results[0].group, 1)
})

test('groups fit on one page unless larger than the verification limit, then split without singletons', () => {
  const groups = [9, 2, 7, 21, 8, 11, 3].map((length, i) => Array.from({ length }, (_, j) => `${i}-${j}`))
  const pages = duplicatePages(groups, 10)
  assert.deepEqual(pages.map((p) => p.ids.length), [9, 9, 10, 9, 10, 9, 5])
  assert.deepEqual(pages.flatMap((p) => p.ids), groups.flat())
  const rows = duplicateRows(pages[4], pages[4].ids.toReversed().map((id) => ({ id })), false)
  assert.deepEqual(rows.results.map((row) => row.id), pages[4].ids)
  assert.equal(rows.results[0].groupSize, 21)
  assert.equal(rows.results[0].groupRange, ' · 本页第 20–21 份')
  assert.equal(rows.results[2].group, 5)
  assert.equal(rows.results[2].groupSize, 8)
  assert.equal(rows.results[2].groupRange, '')
  const outdated = duplicateRows(pages[4], pages[4].ids.slice(1).map((id) => ({ id })), false)
  assert.equal(outdated.outdated, true)
  assert.equal(outdated.results.length, 8)
  assert.equal(outdated.results[0].group, 5)
})

test('all group sizes and page boundaries keep complete, stable, bounded and comparable results', () => {
  for (let limit = 3; limit <= 40; limit++) {
    const groups = Array.from({ length: 160 }, (_, i) =>
      Array.from({ length: i + 2 }, (_, j) => `${i}-${j}`))
    const pages = duplicatePages(groups, limit)
    assert.deepEqual(pages.flatMap((p) => p.ids), groups.flat())
    for (const page of pages) {
      assert.ok(page.ids.length <= limit)
      assert.deepEqual(page.parts.flatMap((p) => p.ids), page.ids)
      for (const part of page.parts) {
        assert.ok(part.ids.length >= 2)
        if (part.size <= limit) assert.equal(part.size, part.ids.length)
        assert.deepEqual(part.ids, groups[part.group - 1].slice(part.start, part.start + part.ids.length))
      }
    }
  }
  assert.deepEqual(duplicatePages([], 10), [])
  assert.throws(() => duplicatePages([['a', 'b']], 2))
})
