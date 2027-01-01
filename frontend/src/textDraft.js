import { invalidReason, maxFileBytes } from './documentFormats.js'

// 草稿只存在于当前对话框。文件名由用户明确输入，避免将正文片段用作文件名。
export function draftFilename(title, format) {
  if (!['txt', 'md'].includes(format)) return { error: '请选择 TXT 或 Markdown' }
  const base = title.trim().replace(/\.(?:txt|md)$/i, '').trim()
  if (!base.replace(/[. ]/g, '')) return { error: '请填写资料名称' }
  if (/["\\/\p{C}\p{Zl}\p{Zp}]/u.test(base)) return { error: '名称中不能包含路径、双引号或不可见字符' }
  const name = base + '.' + format
  if (name.length > 360 || [...name].length > 180) return { error: '资料名称连同扩展名最多 180 个字符' }
  return { name }
}

export function draftBody(text) {
  // Blob 会用替代字符处理未成对的 UTF-16 码元，因此先验证原始字符串。
  if (/[\uD800-\uDFFF]/u.test(text) || text.includes('\0')) return { error: '正文包含无效字符，请核对原文' }
  if (!text.trim()) return { error: '请输入或粘贴正文' }
  if (text.length > maxFileBytes) return { error: '正文超过 10 MiB，请分段导入' }
  const blob = new Blob([text])
  if (blob.size > maxFileBytes) return { error: '正文超过 10 MiB，请分段导入' }
  return { blob }
}

export function draftDocument(title, format, body) {
  const { name, error } = draftFilename(title, format)
  if (error || body.error) return { error: error || body.error }
  const type = format === 'md' ? 'text/markdown' : 'text/plain'
  const file = new File([body.blob], name, { type })
  const invalid = invalidReason(file)
  return invalid ? { error: invalid } : { file }
}
