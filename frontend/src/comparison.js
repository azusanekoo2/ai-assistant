// 交换方向是浏览器内的展示操作。保留同一页的对齐结果，避免重复查询或改变相同片段的配对。
export function reverseComparison(data) {
  const { added, removed } = data.counts
  const swap = { added: 'removed', removed: 'added' }
  return {
    ...data, left: data.right, right: data.left,
    counts: { ...data.counts, added: removed, removed: added },
    rows: data.rows.map(({ kind, left, right }) => ({ kind: swap[kind] || kind, left: right, right: left })),
  }
}

// 去掉共同前后缀，按 Unicode 字符处理，避免在非 BMP 字符中间切断。
export function changedSpan(text, other) {
  const a = Array.from(text)
  const b = Array.from(other)
  const common = Math.min(a.length, b.length)
  let start = 0
  let tail = 0
  while (start < common && a[start] === b[start]) start++
  while (tail < common - start && a[a.length - 1 - tail] === b[b.length - 1 - tail]) tail++
  const end = a.length - tail
  return [a.slice(0, start).join(''), a.slice(start, end).join(''), a.slice(end).join('')]
}
