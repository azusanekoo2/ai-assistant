import { authFetch, authJson, identitySignal, privateQuery } from './http.js'
import { matchesPreview, passageRequest } from '../passageSelection.js'

const PREFLIGHT_BYTES = 256 * 1024

export const LIBRARY_PAGE_SIZE = 40

export async function fetchLibrary(signal) {
  const data = await authJson(`/api/documents?limit=${LIBRARY_PAGE_SIZE}`, '获取知识库列表失败', { signal, cache: 'no-store' })
  const documents = data.documents || []
  // 旧服务器忽略 limit 并返回全部资料。此时保留原搜索接口和范围校验。
  const paged = Number.isSafeInteger(data.total) && data.total >= documents.length && 'next_cursor' in data
  return {
    catalog: { documents, paged, total: paged ? data.total : documents.length, cursor: data.next_cursor ?? null },
    pendingUploads: data.pending_uploads || [],
  }
}

export function fetchDocumentPage({ term, filters, cursor }, signal) {
  return privateQuery('/api/documents/page', '读取资料列表失败', {
    query: term, ...filters, cursor, limit: LIBRARY_PAGE_SIZE,
  }, signal)
}

export function resolveDocuments(ids, signal) {
  return privateQuery('/api/documents/resolve', '核对所选资料失败', { document_ids: ids },
    AbortSignal.any([signal, AbortSignal.timeout(12_000)]))
}

// 与服务端使用相同的文件种类。旧服务用 text 解析过的 UTF-16/32 可能含乱码。
export function uploadKind(name, bytes) {
  if (/\.pdf$/i.test(name)) return 'pdf'
  if (/\.docx$/i.test(name)) return 'docx'
  const [a, b, c, d] = new Uint8Array(bytes, 0, Math.min(4, bytes.byteLength))
  if ((a === 0xff && b === 0xfe && c === 0 && d === 0) ||
      (a === 0 && b === 0 && c === 0xfe && d === 0xff)) return 'utf32'
  if ((a === 0xff && b === 0xfe) || (a === 0xfe && b === 0xff)) return 'utf16'
  return 'text'
}

async function preflight(file, signal, path) {
  if (!globalThis.crypto?.subtle) return null
  const bytes = await file.arrayBuffer()
  const kind = uploadKind(file.name, bytes)
  signal.throwIfAborted()
  let digest
  try {
    digest = await crypto.subtle.digest('SHA-256', bytes)
  } catch {
    // 部分浏览器仅暴露接口而不支持摘要算法，仍使用服务端切片校验。
    return null
  }
  const sha256 = [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, '0')).join('')
  signal.throwIfAborted()
  try {
    const response = await authFetch(`${path}/preflight`, '核对文档失败', {
      method: 'POST', signal: AbortSignal.any([signal, AbortSignal.timeout(12_000)]),
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ kind, size: file.size, sha256 }),
    })
    const result = await response.json()
    if (result.status === 'completed') return result.document
    if (result.status === 'pending') {
      return { ...result, reused: true, retryAfter: response.headers.get('Retry-After') }
    }
  } catch (err) {
    if (err.status === 422 && kind === 'docx') throw new Error('当前服务不支持 DOCX 导入，请更新服务')
    if (err.status === 422 && (kind === 'utf16' || kind === 'utf32')) {
      throw new Error('服务暂未支持该编码。请更新服务或另存为 UTF-8 后上传')
    }
    if (err.status !== 404 && err.status !== 405) throw err
  }
  return null
}

export async function uploadDocument(file, signal, keywordOnly = false) {
  // 小文件省去一次往返。无 Web Crypto 或服务端未升级时依然可正常上传。
  signal = identitySignal(signal)
  signal.throwIfAborted()
  const path = keywordOnly ? '/api/documents/keyword' : '/api/documents'
  const large = file.size >= PREFLIGHT_BYTES
  if (large) {
    const hit = await preflight(file, signal, path)
    signal.throwIfAborted()
    if (hit) return hit
  }
  const body = new FormData()
  body.append('file', file)
  const response = await authFetch(path, '上传失败', {
    method: 'POST', body, headers: large && !keywordOnly ? { Prefer: 'respond-async' } : {},
    signal: AbortSignal.any([signal, AbortSignal.timeout(600_000)]),
  })
  return uploadResult(response, signal)
}

export function inspectImport(file, signal) {
  const body = new FormData()
  body.append('file', file)
  return authJson('/api/documents/import/inspect', '文件检查失败', {
    method: 'POST', body, signal: AbortSignal.any([signal, AbortSignal.timeout(120_000)]),
  })
}

// 独立接口要求原始文件和检查结果一致。失败时不退回普通上传。
export async function confirmImport(file, plan, signal) {
  signal = identitySignal(signal)
  signal.throwIfAborted()
  if (!['hybrid', 'keyword'].includes(plan?.mode) || !/^[a-f0-9]{64}$/.test(plan.plan_id)) {
    throw new Error('请重新检查文件后再导入')
  }
  const body = new FormData()
  body.append('file', file)
  body.append('mode', plan.mode)
  body.append('plan_id', plan.plan_id)
  body.append('confirmed', 'true')
  const background = plan.mode === 'hybrid' && (plan.batches > 1 || file.size >= PREFLIGHT_BYTES)
  const response = await authFetch('/api/documents/import/confirm', '导入失败', {
    method: 'POST', body, headers: background ? { Prefer: 'respond-async' } : {},
    signal: AbortSignal.any([signal, AbortSignal.timeout(600_000)]),
  })
  return uploadResult(response, signal)
}

export async function upgradeDocument(docId, plan, signal) {
  signal = identitySignal(signal)
  const headers = { 'Content-Type': 'application/json' }
  if (plan.batches > 1) headers.Prefer = 'respond-async'
  const data = { plan_id: plan.plan_id, confirmed: true }
  if (plan.replace_existing === true) data.replace_existing = true
  const response = await authFetch(`/api/documents/${encodeURIComponent(docId)}/semantic`, '建立语义索引失败', {
    method: 'POST', headers, body: JSON.stringify(data),
    signal: AbortSignal.any([signal, AbortSignal.timeout(180_000)]),
  })
  return uploadResult(response, signal)
}

async function uploadResult(response, signal) {
  const data = await response.json()
  signal.throwIfAborted()
  if (response.status === 202) return { ...data, reused: false, retryAfter: response.headers.get('Retry-After') }
  return data
}

export function deleteDocument(id, bookmarkRevision, signal) {
  const suffix = bookmarkRevision == null ? '' : `?bookmark_revision=${encodeURIComponent(bookmarkRevision)}`
  return authJson(`/api/documents/${encodeURIComponent(id)}${suffix}`, '删除文档失败', { method: 'DELETE', signal })
}

export async function fetchUploadStatus(id, signal) {
  const res = await authFetch(
    `/api/documents/uploads/${encodeURIComponent(id)}`, '查询进度失败', { signal, cache: 'no-store' },
  )
  return { ...await res.json(), retryAfter: res.headers.get('Retry-After') }
}

export function searchDocuments(q, offset, signal) {
  return privateQuery('/api/documents/search', '查找资料失败', { query: q, offset }, signal)
}

export function readChunks(id, page, size, q, signal) {
  const path = `/api/documents/${encodeURIComponent(id)}/chunks`
  if (q) return privateQuery(path, '加载片段失败', { query: q, page, size }, signal)
  const params = new URLSearchParams({ page, size })
  return authJson(`${path}?${params}`, '加载片段失败', { signal, cache: 'no-store' })
}

export function renameDocument(id, filename) {
  return authJson(`/api/documents/${encodeURIComponent(id)}`, '重命名失败', {
    method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ filename }),
  })
}

export function fetchDuplicateGroups(signal, details = false) {
  const url = '/api/documents/duplicates' + (details ? '?details=true' : '')
  return authJson(url, '检查重复资料失败', { signal, cache: 'no-store' })
}

export function fetchReferences(id, signal, offset = 0, limit = 5) {
  const params = new URLSearchParams({ limit, offset })
  return authJson(`/api/documents/${encodeURIComponent(id)}/references?${params}`, '核对引用记录失败',
    { signal, cache: 'no-store' })
}

export async function previewPassages(positions, signal) {
  const result = await privateQuery('/api/documents/passages/preview', '无法核对选段',
    passageRequest(positions), AbortSignal.any([signal, AbortSignal.timeout(15_000)]))
  if (!matchesPreview(result, positions)) throw new Error('返回的原文范围不符，请重新核对')
  return result
}

export function retrievePassages(query, ids, useSemantic, signal) {
  return privateQuery('/api/documents/retrieve', '查找片段失败',
    { query, document_ids: ids, use_semantic: useSemantic === true },
    AbortSignal.any([identitySignal(signal), AbortSignal.timeout(90_000)]))
}

export const COMPARISON_PAGE_SIZE = 6

export function compareDocuments(ids, { offset, includeEqual }, signal) {
  return privateQuery('/api/documents/compare', '对比资料失败',
    { document_ids: ids, include_equal: includeEqual, offset, limit: COMPARISON_PAGE_SIZE },
    AbortSignal.any([identitySignal(signal), AbortSignal.timeout(30_000)]))
}

export function locatePdfPage(id, page, signal) {
  return authJson(`/api/documents/${encodeURIComponent(id)}/pdf-pages/${page}`, '定位 PDF 页码失败', {
    signal: AbortSignal.any([signal, AbortSignal.timeout(12_000)]), cache: 'no-store',
  })
}
