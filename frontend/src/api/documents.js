import { authFetch, authJson } from './http.js'

export async function fetchDocuments(signal) {
  const data = await authJson('/api/documents', '获取知识库列表失败', { signal })
  return data.documents || []
}

export function uploadDocument(file, signal) {
  const body = new FormData()
  body.append('file', file)
  return authJson('/api/documents', '上传失败', {
    method: 'POST', body, signal: AbortSignal.any([signal, AbortSignal.timeout(600_000)]),
  })
}

export function deleteDocument(id) {
  return authJson(`/api/documents/${encodeURIComponent(id)}`, '删除文档失败', { method: 'DELETE' })
}

export async function fetchUploadStatus(id, signal) {
  const res = await authFetch(
    `/api/documents/uploads/${encodeURIComponent(id)}`, '查询进度失败', { signal, cache: 'no-store' },
  )
  return { ...await res.json(), retryAfter: res.headers.get('Retry-After') }
}

export function searchDocuments(q, offset, signal) {
  const params = new URLSearchParams({ q, offset })
  return authJson(`/api/documents/search?${params}`, '查找资料失败', { signal, cache: 'no-store' })
}

export function readChunks(id, page, size, q, signal) {
  const params = new URLSearchParams({ page, size, q })
  return authJson(`/api/documents/${encodeURIComponent(id)}/chunks?${params}`, '加载片段失败',
    { signal, cache: 'no-store' })
}

export function renameDocument(id, filename) {
  return authJson(`/api/documents/${encodeURIComponent(id)}`, '重命名失败', {
    method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ filename }),
  })
}
