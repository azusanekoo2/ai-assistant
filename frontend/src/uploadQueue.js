import { uploadDocument } from './api/documents.js'
import { waitForUpload } from './waitForUpload.js'

const PARALLEL = 2

function invalidReason(file) {
  if (!/\.(txt|md|pdf)$/i.test(file.name)) return '仅支持 .txt、.md 和 .pdf 文件'
  if (file.size > 10 * 1024 * 1024) return '文件超过 10 MB，请拆分后上传'
  if (!file.size) return '文件为空'
  return ''
}

/** 队列只在已登录工作区内存中存在。组件只看到快照，文件与任务号不会写入浏览器存储。 */
export function createUploadQueue(
  onJobs, onDocument,
  { upload = uploadDocument, follow = waitForUpload } = {},
) {
  let jobs = []
  let sequence = 0
  const notify = () => onJobs(jobs.map(({ id, name, state, message, uploadId, file, docId }) => ({
    id, name, state, message, docId, canRetry: Boolean(file), resumable: Boolean(uploadId),
  })))

  function pump() {
    let slots = PARALLEL - jobs.filter((item) => item.controller).length
    for (const job of jobs) {
      if (!slots) break
      if (job.state !== 'queued') continue
      slots--
      const controller = new AbortController()
      job.controller = controller
      job.state = job.uploadId ? 'waiting' : 'uploading'
      run(job, controller)
    }
    notify()
  }

  async function run(job, controller) {
    const { signal } = controller
    try {
      let doc
      let retryAfter = 0
      if (!job.uploadId) {
        try {
          doc = await upload(job.file, signal)
        } catch (error) {
          if (!error.uploadId || signal.aborted) throw error
          job.uploadId = error.uploadId
          retryAfter = error.retryAfter
          job.state = 'waiting'
          notify()
        }
      }
      if (job.uploadId) {
        doc = await follow({ uploadId: job.uploadId, retryAfter, signal })
      }
      signal.throwIfAborted()
      onDocument(doc)
      job.docId = doc.id
      job.state = doc.reused ? 'reused' : 'done'
      job.message = doc.reused ? `内容已存在，已复用「${doc.filename}」的索引。` : '已添加'
      job.file = job.uploadId = null
    } catch (error) {
      if (signal.aborted) return
      job.state = 'error'
      if (!error.resumable) job.uploadId = null
      job.message = error.name === 'TimeoutError'
        ? '等待超时，请先检查文档列表'
        : error instanceof TypeError ? '网络中断，请检查文档列表后重试' : error.message
    } finally {
      if (job.controller === controller) {
        job.controller = null
        pump()
      }
    }
  }

  function stop(job) {
    job.controller?.abort()
    job.controller = null
  }

  return {
    add(files) {
      if (!files.length) return
      jobs = jobs.filter((job) => !job.docId)
      for (const file of files) {
        const message = invalidReason(file)
        jobs.push({
          id: ++sequence, name: file.name, state: message ? 'error' : 'queued',
          message, file: message ? null : file,
        })
      }
      pump()
    },
    pause(id) {
      const job = jobs.find((item) => item.id === id)
      if (!job?.controller) return
      stop(job)
      job.state = 'error'
      job.message = '已停止等待，文档可能仍在处理'
      pump()
    },
    retry(id) {
      const job = jobs.find((item) => item.id === id)
      if (job?.state !== 'error' || !job.file) return
      job.state = 'queued'
      job.message = ''
      pump()
    },
    dismiss(id) {
      jobs = jobs.filter((job) => job.id !== id || job.controller)
      notify()
    },
    removed(docId) {
      jobs = jobs.filter((job) => job.docId !== docId)
      notify()
    },
    clear() {
      jobs.forEach(stop)
      jobs = []
    },
  }
}
