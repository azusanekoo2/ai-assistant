/** 只接受显式 http(s) 网址，按浏览器实际解析的主机名提示去向。 */
export function externalUrl(raw) {
  if (typeof raw !== 'string' || !/^https?:\/\/[^/]/i.test(raw) || /[\\\u0000-\u001f\u007f]/.test(raw)) return null
  try {
    const parsed = new URL(raw)
    return !parsed.username && !parsed.password && parsed.hostname ? parsed : null
  } catch {
    return null
  }
}
