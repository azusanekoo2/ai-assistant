import assert from 'node:assert/strict'
import test from 'node:test'
import { coverageText, currentScope, focusScope, lastTarget, libraryEvidence, libraryWarning, scopeLabel, sourceMatch } from '../src/documentScope.js'

const docs = [
  { id: 'one', filename: '原文.md', chunk_count: 20, index_mode: 'keyword' },
  { id: 'two', filename: '参考.txt', chunk_count: 1, index_mode: 'hybrid' },
]
const chunk = { mode: 'chunk', chunk_index: 17 }

test('rename or upgrade keeps the selected original chunk without retaining old document metadata', () => {
  const saved = focusScope([docs[0]], chunk)
  const live = currentScope(saved, [{ ...docs[0], filename: '更新.md', index_mode: 'hybrid' }])
  assert.equal(live[0].index_mode, 'hybrid')
  assert.equal(scopeLabel(live), '片段 17 · 更新.md')
  assert.equal(scopeLabel(saved), '片段 17 · 原文.md')
  assert.match(coverageText(live, 12), /仅将这一段/)
  assert.match(coverageText(live), /暂不支持/)
  assert.equal(scopeLabel(focusScope(live)), '仅查 更新.md')
})

test('overview labels distinguish all extracts, sampling, and selections missing after reload', () => {
  const selection = focusScope(docs, { mode: 'overview' })
  const live = currentScope(selection, docs)
  assert.equal(scopeLabel(live), '概览 · 2 份资料')
  assert.match(coverageText(live, 12), /21 个片段，抽取 12 段/)
  assert.match(coverageText([live[1]], 12), /全部 1 个片段/)
  const stale = currentScope(selection, [docs[1]])
  assert.equal(stale[0].missing, true)
  assert.equal(stale.length, 2)
  assert.match(scopeLabel(stale), /失效/)
  assert.equal(coverageText(stale, 12), '')
  assert.equal(coverageText([], 12), '')
})

test('direct sources never show a made-up relevance score', () => {
  assert.equal(sourceMatch({ match_mode: 'overview', sampled: true }), '抽样概览')
  assert.equal(sourceMatch({ match_mode: 'overview', sampled: false }), '完整概览')
  assert.equal(sourceMatch({ match_mode: 'chunk' }), '指定原文')
  assert.equal(sourceMatch({ match_mode: 'keyword' }), '关键词匹配')
  assert.equal(sourceMatch({ vector_score: 0.851 }), '相关度 85%')
})

test('全库问答由最近提问恢复，普通聊天和选定文档保持原有范围', () => {
  const regular = { role: 'user', content: '普通问题' }
  const all = { role: 'user', trace: { library_only: true }, document_scope: [] }
  const fixed = { role: 'user', document_scope: [docs[0]] }
  const answer = { role: 'assistant', trace: { library_only: true } }
  assert.deepEqual(lastTarget([fixed, all, answer]), { libraryOnly: true, selected: [] })
  assert.deepEqual(lastTarget([all, regular, answer]), { libraryOnly: false, selected: [] })
  assert.deepEqual(lastTarget([all, fixed]), { libraryOnly: false, selected: [docs[0]] })
  assert.deepEqual(lastTarget([]), { libraryOnly: false, selected: [] })
})

test('恢复的全库问答在空库、服务版本不符或记录冲突时禁用发送', () => {
  assert.match(libraryWarning(false, 25, []), /不支持/)
  assert.match(libraryWarning(true, 0, []), /资料库为空/)
  assert.match(libraryWarning(true, 20, docs), /范围不一致/)
  assert.equal(libraryWarning(true, 250, []), '')
})

test('全库回答按实际调用区分未查询、仅查目录和没有正文，不显示在未完成或有来源的回答上', () => {
  const trace = { library_only: true, steps: [{ kind: 'llm', tools: ['list_documents'] }] }
  assert.match(libraryEvidence({ trace }), /未调用资料工具/)
  trace.steps.push({ kind: 'tool', name: 'list_documents' })
  assert.match(libraryEvidence({ trace }), /仅查询了资料目录/)
  trace.steps.push({ kind: 'tool', name: 'search_documents', hits: 0, status: 'error' })
  assert.match(libraryEvidence({ trace }), /未返回原文片段/)
  assert.equal(libraryEvidence({ trace, streaming: true }), '')
  assert.equal(libraryEvidence({ trace, sources: [{}] }), '')
  assert.equal(libraryEvidence({ trace, finishStatus: 'failed' }), '')
  assert.equal(libraryEvidence({ trace: { ...trace, finish_status: 'stopped' } }), '')
  assert.equal(libraryEvidence({ trace: { steps: trace.steps } }), '')
  assert.equal(libraryEvidence({}), '')
})
