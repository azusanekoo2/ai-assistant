import { LIBRARY_PAGE_SIZE } from './api/documents.js'

// 小资料库可以沿用原来的即时更新。首页已满时，以服务器的顺序、任务和总数为准。
// 新增和复用都可能来自另一标签页，不能靠当前页猜测总数。
export function afterImport(previous, doc) {
  const { documents, paged, cursor } = previous
  if (paged && (cursor || documents.length >= LIBRARY_PAGE_SIZE || previous.stale)) {
    return { ...previous, stale: true, documents: documents.map((row) => row.id === doc.id ? doc : row) }
  }
  const next = [doc, ...documents.filter((item) => item.id !== doc.id)]
  return { ...previous, documents: next, total: next.length }
}

export function afterRemoval(previous, id) {
  const documents = previous.documents.filter((d) => d.id !== id)
  return {
    ...previous, documents, stale: previous.stale || Boolean(previous.cursor),
    total: previous.cursor ? Math.max(documents.length, previous.total - 1) : documents.length,
  }
}

export function unavailableIds(ids, documents) {
  const present = new Set(documents.map((doc) => doc.id))
  return [...new Set(ids.filter((id) => !present.has(id)))]
}

export function verifiedRows(ids, rows) {
  const allowed = new Set(ids)
  const result = []
  for (const doc of rows) {
    if (!allowed.delete(doc.id)) throw new Error('返回的资料范围不符')
    result.push(doc)
  }
  return result
}
