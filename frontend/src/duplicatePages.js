// 一页最多核对一次 /resolve 允许的文档数。普通组不拆页，超大组的每一页至少能对比两份。
export function duplicatePages(groups, limit) {
  if (!Number.isSafeInteger(limit) || limit < 3) throw new Error('重复资料分页大小不正确')
  const pages = []
  let page = null
  for (const [index, ids] of groups.entries()) {
    if (ids.length < 2) continue
    let start = 0
    while (start < ids.length) {
      const remaining = ids.length - start
      const count = remaining === limit + 1 ? limit - 1 : Math.min(limit, remaining)
      if (!page || page.ids.length + count > limit || (start === 0 && remaining > limit)) {
        page = { ids: [], parts: [] }
        pages.push(page)
      }
      const part = ids.slice(start, start + count)
      page.ids.push(...part)
      page.parts.push({ group: index + 1, size: ids.length, start, ids: part })
      start += count
    }
  }
  return pages
}

// 元信息查询按上传时间排序。按组序重排；缺失成员时只展示仍能互相核对的文件。
// 多页结果保留原编号，避免一页的文件失效后与其他页面的分组混淆。
export function duplicateRows(page, documents, singlePage) {
  const byId = new Map(documents.map((doc) => [doc.id, doc]))
  const results = []
  let outdated = false
  let total = 0
  for (const { group, size, start, ids } of page.parts) {
    const available = ids.map((id) => byId.get(id)).filter(Boolean)
    const missing = available.length !== ids.length
    if (missing) outdated = true
    if (available.length < 2) continue
    total++
    const groupNumber = singlePage ? total : group
    const range = size === ids.length ? '' : missing
      ? ' · 仅本页可用项' : ` · 本页第 ${start + 1}–${start + ids.length} 份`
    available.forEach((doc, i) => results.push({
      ...doc, group: groupNumber, groupSize: i === 0 ? (missing ? available.length : size) : null,
      groupRange: range,
    }))
  }
  return { results, outdated, total }
}
