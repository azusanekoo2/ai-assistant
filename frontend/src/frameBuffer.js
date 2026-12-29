// 同一帧只重绘一次 Markdown，结束或中断时立即交付未显示的正文。
export function frameBuffer(emit, schedule = requestAnimationFrame, cancel = cancelAnimationFrame) {
  let text = ''
  let frame = null
  function flush() {
    if (frame !== null) cancel(frame)
    frame = null
    if (!text) return
    const content = text
    text = ''
    emit(content)
  }
  return {
    append(chunk) {
      text += chunk
      if (frame === null) frame = schedule(flush)
    },
    flush,
  }
}
