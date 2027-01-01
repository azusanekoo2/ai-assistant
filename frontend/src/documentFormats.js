function definitions(types) {
  return {
    types,
    accept: types.map(([ext]) => `.${ext}`).join(','),
    label: types.map(([ext]) => ext.toUpperCase()).join('、'),
  }
}

export const maxFileBytes = 10 * 1024 * 1024
export const basicFormats = definitions([['txt', 'TXT'], ['md', 'Markdown'], ['pdf', 'PDF']])
export const wordFormats = definitions([...basicFormats.types, ['docx', 'Word (.docx)']])

export function invalidReason(file, formats = basicFormats) {
  if (/\.(doc|docm)$/i.test(file.name)) return '请先用 Word 另存为普通 .docx 文件'
  if (!formats.types.some(([ext]) => file.name.toLowerCase().endsWith(`.${ext}`))) {
    if (/\.docx$/i.test(file.name)) return '当前服务未启用 DOCX 导入，请检查服务版本'
    return `仅支持 ${formats.label} 文件`
  }
  if (file.size > maxFileBytes) return '文件超过 10 MB，请拆分后上传'
  if (!file.size) return '文件为空'
  return ''
}
