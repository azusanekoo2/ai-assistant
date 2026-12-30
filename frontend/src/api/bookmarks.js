import { authJson, privateQuery } from './http.js'

export const BOOKMARK_LIMIT = 8
export const NOTE_LIMIT = 2000

const path = '/api/bookmarks'
const bookmarkPath = (item) => `${path}/${encodeURIComponent(item.id)}`
const withTimeout = (signal) => AbortSignal.any([signal, AbortSignal.timeout(15_000)])

export function bookmarkAt(doc, index, signal) {
  return authJson(`/api/documents/${encodeURIComponent(doc)}/chunks/${index}/bookmark`, '加载收藏失败', {
    signal: withTimeout(signal), cache: 'no-store',
  })
}

export function saveBookmark(item, note, signal) {
  const body = item.id
    ? { note, revision: item.revision }
    : { note, doc_id: item.doc_id, chunk_index: item.chunk_index }
  return authJson(item.id ? bookmarkPath(item) : path, '保存收藏失败', {
    method: item.id ? 'PATCH' : 'POST', signal: withTimeout(signal), cache: 'no-store',
    headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  })
}

export function removeBookmark(item, signal) {
  return authJson(`${bookmarkPath(item)}?revision=${encodeURIComponent(item.revision)}`, '移除收藏失败', {
    method: 'DELETE', cache: 'no-store', signal: withTimeout(signal),
  })
}

export function searchBookmarks({ query, onlyNotes, documentIds, offset }, signal) {
  return privateQuery(`${path}/search`, '加载收藏失败', {
    query: query.trim(), document_ids: documentIds, only_notes: onlyNotes, offset, limit: BOOKMARK_LIMIT,
  }, withTimeout(signal))
}
