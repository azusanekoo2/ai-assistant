// 选段与私人收藏相互独立。临时选择中只留原文位置和展示用的文件名。
export function samePosition(a, b) {
  return a.doc_id === b.doc_id && a.chunk_index === b.chunk_index
}

export function positionsFromScope(scope) {
  return scope.flatMap(({ id, filename, focus }) =>
    focus?.mode === 'passages' && Array.isArray(focus.chunk_indices)
      ? focus.chunk_indices.map((chunk_index) => ({ doc_id: id, filename, chunk_index })) : [],
  )
}

export function canAdd(positions, item, maxDocs, maxExcerpts) {
  if (positions.length >= maxExcerpts) return false
  const seen = new Set(positions.map((p) => p.doc_id))
  return seen.has(item.doc_id) || seen.size < maxDocs
}

export function togglePosition(positions, item, maxDocs, maxExcerpts) {
  if (positions.some((p) => samePosition(p, item))) return positions.filter((p) => !samePosition(p, item))
  if (!canAdd(positions, item, maxDocs, maxExcerpts)) return positions
  const { doc_id, chunk_index, filename } = item
  return [...positions, { doc_id, chunk_index, filename }]
}

export function passageRequest(positions) {
  const document_ids = [...new Set(positions.map((p) => p.doc_id))]
  const passages = document_ids.flatMap((id) => positions.filter((p) => p.doc_id === id)
    .map(({ doc_id, chunk_index }) => ({ doc_id, chunk_index }))
    .sort((a, b) => a.chunk_index - b.chunk_index))
  return { document_ids, document_focus: { mode: 'passages', passages } }
}

export function validPassageScope(scope, limit) {
  if (!scope.length || new Set(scope.map((doc) => doc.id)).size !== scope.length) return false
  let count = 0
  for (const doc of scope) {
    const chunks = doc.focus?.chunk_indices
    if (doc.focus?.mode !== 'passages' || !Array.isArray(chunks) || !chunks.length) return false
    if (chunks.some((n, i) => !Number.isSafeInteger(n) || n < 1 || (i && n <= chunks[i - 1]) ||
        (doc.chunk_count != null && n > doc.chunk_count))) return false
    count += chunks.length
  }
  return count <= limit
}

export function matchesPreview(data, positions) {
  const scope = data?.document_scope
  const sources = data?.sources
  if (!Array.isArray(scope) || !Array.isArray(sources) || !positions.length) return false
  if (!validPassageScope(scope, positions.length)) return false
  const expected = passageRequest(positions).document_focus.passages
  const actual = positionsFromScope(scope)
  return sources.length === expected.length && actual.length === expected.length &&
    expected.every((p, i) => samePosition(actual[i], p) && samePosition(sources[i], p) &&
      actual[i].filename === sources[i].filename && typeof sources[i].content === 'string' &&
      sources[i].match_mode === 'passages')
}
