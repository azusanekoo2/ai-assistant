import { inspectImport } from './api/documents.js'
import { invalidReason } from './documentFormats.js'

const opaque = (value) => typeof value === 'string' && /^[0-9a-f]{64}$/.test(value)
const positive = (value) => Number.isSafeInteger(value) && value > 0

function validOption(item, mode) {
  if (item?.status === 'pending') return true
  if (item?.status === 'completed') return Boolean(item.id && typeof item.filename === 'string')
  if (item?.status === 'unavailable') return mode === 'hybrid'
  return item?.status === 'new' && opaque(item.plan_id) &&
    (mode === 'keyword' ? item.batches === 0 : positive(item.batches))
}

export function validReview(data) {
  return opaque(data?.group) && positive(data.chunk_count) && positive(data.characters) &&
    positive(data.index_characters) && typeof data.format === 'string' &&
    typeof data.model === 'string' && Array.isArray(data.warnings) &&
    data.warnings.every((w) => typeof w === 'string') &&
    Array.isArray(data.samples) && data.samples.length === Math.min(3, data.chunk_count) &&
    data.samples.every((s) => positive(s?.chunk_index) && s.chunk_index <= data.chunk_count && typeof s.content === 'string') &&
    ['keyword', 'hybrid'].every((mode) => validOption(data.options?.[mode], mode))
}

// 检查与正式导入相互独立。一个文件失败不阻塞其余文件，中途换号或关闭弹窗不再出队。
export async function inspectFiles(files, signal, onResult, { inspect = inspectImport, formats } = {}) {
  let cursor = 0
  async function worker() {
    while (!signal.aborted && cursor < files.length) {
      const id = cursor++
      const file = files[id]
      const invalid = invalidReason(file, formats)
      if (invalid) {
        onResult({ id, file, error: invalid })
        continue
      }
      let result
      try {
        const data = await inspect(file, signal)
        if (!validReview(data)) throw new Error('检查结果不完整，请重新检查')
        result = { id, file, data }
      } catch (error) {
        const message = error.name === 'TimeoutError' ? '检查超时，请重新检查'
          : error instanceof TypeError ? '网络中断，请重新检查' : error.message
        result = { id, file, error: message }
      }
      if (!signal.aborted) onResult(result)
    }
  }
  await Promise.all([worker(), worker()])
}

// 相同切片只选一个代表文件，始终按用户选择顺序决定默认文件名。含解码警告的文件需手动选入。
export function summarizeReview(rows, mode, choices) {
  const preferred = new Map()
  const unavailable = new Map()
  let pending = 0
  let failed = 0
  for (const { data, id, error } of rows) {
    if (!data) {
      if (error) failed++
      else pending++
      continue
    }
    const option = data.options[mode]
    if (option.status !== 'new') unavailable.set(data.group, option)
    if (!preferred.has(data.group) && !data.warnings.length) preferred.set(data.group, id)
  }
  const items = []
  const models = new Set()
  let batches = 0
  let chunks = 0
  const entries = rows.map((row) => {
    const { data, id, file } = row
    if (!data) return row
    const group = data.group
    const option = unavailable.get(group) || data.options[mode]
    const eligible = option.status === 'new'
    const chosen = choices.has(group) ? choices.get(group) : preferred.get(group)
    const checked = eligible && chosen === id
    if (checked) {
      items.push({ file, mode, plan_id: option.plan_id, batches: option.batches })
      chunks += data.chunk_count
      batches += option.batches
      if (option.batches) models.add(data.model)
    }
    return { ...row, option, eligible, checked, duplicateOf: eligible && !checked ? chosen : null }
  })
  return { entries, items, batches, chunks, pending, failed, models: [...models] }
}
