import { positionsFromScope } from './passageSelection.js'

// 草稿和历史只保存当时选中的资料及阅读方式。重命名或原位升级后使用最新的元数据。
export function currentScope(selected, documents) {
  return selected.map((d) => {
    const live = documents.find((doc) => doc.id === d.id)
    return live ? { ...live, focus: d.focus } : { ...d, missing: true }
  })
}

export const focusScope = (docs, focus) => docs.map(({ id, filename }) => ({ id, filename, focus }))

export function scopeLabel(scope) {
  if (!scope.length) return ''
  if (scope.some((d) => d.missing)) return '所选资料已失效，请重新选择'
  const { focus } = scope[0]
  const title = scope.length === 1 ? scope[0].filename : `${scope.length} 份资料`
  if (focus?.mode === 'chunk') return `片段 ${focus.chunk_index} · ${title}`
  if (focus?.mode === 'passages') return `已选 ${positionsFromScope(scope).length} 段 · ${title}`
  if (focus?.mode === 'overview') return `概览 · ${title}`
  return `仅查 ${title}`
}

export function coverageText(scope, limit) {
  const focus = scope[0]?.focus
  if (!focus || scope.some((d) => d.missing)) return ''
  if (!limit) return '当前服务暂不支持原文提问，请刷新或切换为检索'
  if (focus.mode === 'passages') return '仅发送所选原文、问题和同范围对话，不含私人备注'
  if (focus.mode === 'chunk') return '仅将这一段原文和同范围对话发给模型'
  const total = scope.reduce((n, d) => n + d.chunk_count, 0)
  return total > limit
    ? `共 ${total} 个片段，抽取 ${limit} 段发给模型，覆盖每份资料`
    : `将全部 ${total} 个片段发给对话模型`
}

export function sourceMatch(src) {
  if (src.match_mode === 'passages') return '手动选段'
  if (src.match_mode === 'chunk') return '指定原文'
  if (src.match_mode === 'overview') return src.sampled ? '抽样概览' : '完整概览'
  if (src.match_mode === 'keyword') return '关键词匹配'
  return `相关度 ${Math.round((src.vector_score || 0) * 100)}%`
}
