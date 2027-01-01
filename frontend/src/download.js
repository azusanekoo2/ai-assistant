import { authBlob } from './api/http.js'

const validFormat = (format) => format === 'txt' || format === 'json'

export async function requestFile(path, format, fallback, options) {
  if (!validFormat(format)) throw new Error('未知下载格式')
  const mime = format === 'txt' ? 'text/plain' : 'application/json'
  const file = await authBlob(path, fallback, { ...options, cache: 'no-store' })
  if (!file.size || file.type.split(';')[0] !== mime) throw new Error('导出内容无效')
  return file
}

export function saveFile(file, format, name) {
  if (!validFormat(format) || !['conversation', 'bookmarks'].includes(name)) throw new Error('未知下载格式')
  const stamp = new Date().toISOString().slice(0, 19).replace(/[:-]/g, '') + 'Z'
  download(file, `${name}-${stamp}.${format}`)
}

export function saveTextDraft(file) {
  if (!/\.(txt|md)$/.test(file.name)) throw new Error('未知草稿格式')
  download(file, file.name)
}

function download(file, filename) {
  const url = URL.createObjectURL(file)
  try {
    const link = document.createElement('a')
    link.href = url
    link.download = filename
    link.click()
  } finally {
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  }
}
