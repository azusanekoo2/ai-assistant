import assert from 'node:assert/strict'
import test from 'node:test'
import { groupRows } from '../src/useDuplicateReview.js'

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
