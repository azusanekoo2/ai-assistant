import { fetchUploadStatus } from './api/documents.js'

const POLL_BUDGET = 180_000
const MAX_POLLS = 36
const MAX_FAILURES = 3

function wait(ms, signal) {
  signal.throwIfAborted()
  return new Promise((resolve, reject) => {
    const abort = () => {
      clearTimeout(timer)
      reject(signal.reason)
    }
    const timer = setTimeout(() => {
      signal.removeEventListener('abort', abort)
      resolve()
    }, ms)
    signal.addEventListener('abort', abort, { once: true })
  })
}

function interval(retryAfter) {
  const seconds = Number(retryAfter)
  return Number.isFinite(seconds) && seconds > 0 ? Math.max(1000, seconds * 1000) : 5000
}

function paused(message) {
  return Object.assign(new Error(message), { resumable: true })
}

/** 跟进 202 回执、409 重复任务或刷新后恢复的任务。暂停后可由用户继续查询，绝不自动重发文件。 */
export async function waitForUpload(
  { uploadId, retryAfter, signal, onProgress },
  { check = fetchUploadStatus, sleep = wait, now = Date.now } = {},
) {
  const deadline = now() + POLL_BUDGET
  let delay = retryAfter === 0 ? 0 : interval(retryAfter)
  let failures = 0
  for (let attempt = 0; attempt < MAX_POLLS; attempt++) {
    signal.throwIfAborted()
    if (now() + delay >= deadline) break
    if (delay) await sleep(delay, signal)
    const remaining = deadline - now()
    if (remaining <= 0) break
    const timeout = AbortSignal.timeout(Math.min(12_000, remaining))
    let result
    try {
      result = await check(uploadId, AbortSignal.any([signal, timeout]))
      signal.throwIfAborted()
      timeout.throwIfAborted()
    } catch (err) {
      signal.throwIfAborted()
      if (err.status === 404) throw new Error('任务已结束或文档已删除，请检查列表后重试')
      if (err.name === 'AbortError' || (err.status < 500 && err.status !== 429)) throw err
      if (++failures >= MAX_FAILURES) throw paused('暂时无法查询进度，请检查网络')
      delay = Math.max(interval(err.retryAfter), 5000 * failures)
      continue
    }
    if (result.status === 'completed' && result.document?.id) return result.document
    if (result.status === 'expired') throw new Error('处理已超时，可重新上传')
    if (result.status !== 'pending') throw paused('暂时无法确认进度')
    onProgress?.(result)
    failures = 0
    delay = interval(result.retryAfter)
  }
  throw paused('已暂停等待，文档可能仍在处理')
}
