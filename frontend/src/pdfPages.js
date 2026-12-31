// 物理页号从 1 开始。只合并实际连续的页，避免把跳过的空页标为引用。
export function pdfPages(numbers) {
  if (!Array.isArray(numbers) || !numbers.length) return ''
  const spans = []
  let start
  let end = 0
  const finish = () => spans.push(start === end ? String(end) : `${start}–${end}`)
  for (const n of numbers) {
    if (!Number.isSafeInteger(n) || n < 1 || n > 2147483647 || n <= end) return ''
    if (!end || n !== end + 1) {
      if (end) finish()
      start = n
    }
    end = n
  }
  finish()
  return `PDF 第 ${spans.join('、')} 页`
}

export function pdfSuffix(item) {
  const label = pdfPages(item?.pdf_pages)
  return label ? ` · ${label}` : ''
}

export function pdfDestination(data, target, pageCount, chunkCount) {
  if (data?.page !== target || data?.page_count !== pageCount) return undefined
  const { first_chunk: first, last_chunk: last } = data
  if (first === null && last === null) return null
  if (!Number.isSafeInteger(first) || !Number.isSafeInteger(last) || first < 1 ||
      last < first || last > chunkCount) return undefined
  return first
}
