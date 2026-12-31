import { requestFile } from '../download.js'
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

function filters({ query, onlyNotes, documentIds }) {
  return { query: query.trim(), document_ids: documentIds, only_notes: onlyNotes }
}

export function searchBookmarks(request, signal) {
  return privateQuery(`${path}/search`, '加载收藏失败', {
    ...filters(request), offset: request.offset, limit: BOOKMARK_LIMIT,
  }, withTimeout(signal))
}

function validPlan(plan) {
  return typeof plan === 'string' && /^[a-f0-9]{64}$/.test(plan)
}

export async function previewBookmarks(request, signal) {
  const info = await privateQuery(`${path}/export/preview`, '核对收藏失败', filters(request), withTimeout(signal))
  const { total, document_count: count, note_count: notes, plan_id: plan } = info
  if (![total, count, notes].every((n) => Number.isSafeInteger(n) && n >= 0) ||
      count > total || notes > total || (total ? !count || !validPlan(plan) : plan !== null)) {
    throw new Error('核对收藏失败')
  }
  return info
}

export async function exportBookmarks(request, { plan, format, includeContent, includeNotes }, signal) {
  if (!validPlan(plan)) throw new Error('请重新核对导出范围')
  return requestFile(`${path}/export`, format, '导出收藏失败', {
    method: 'POST', signal, headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      ...filters(request), format, plan_id: plan, confirmed: true,
      include_content: includeContent === true, include_notes: includeNotes === true,
    }),
  })
}
