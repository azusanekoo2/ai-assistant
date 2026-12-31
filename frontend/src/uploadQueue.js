import { confirmImport, upgradeDocument, uploadDocument } from './api/documents.js'
import { waitForUpload } from './waitForUpload.js'

const PARALLEL = 2

export function invalidReason(file) {
  if (!/\.(txt|md|pdf)$/i.test(file.name)) return '仅支持 .txt、.md 和 .pdf 文件'
  if (file.size > 10 * 1024 * 1024) return '文件超过 10 MB，请拆分后上传'
  if (!file.size) return '文件为空'
  return ''
}

/** 队列只在已登录工作区内存中存在。组件只看到快照，文件与任务号不会写入浏览器存储。 */
export function createUploadQueue(
  onJobs, onDocument,
  { upload = uploadDocument, follow = waitForUpload, upgrade = upgradeDocument, confirm = confirmImport } = {},
) {
  let jobs = []
  let sequence = 0
  const notify = () => onJobs(jobs.map(({ id, name, state, message, uploadId, file, docId, completed, total, keywordOnly, upgradeId }) => ({
    id, name, state, message, docId, completed, total, keywordOnly, upgradeId, canRetry: Boolean(file || uploadId), resumable: Boolean(uploadId),
  })))

  function pump() {
    let slots = PARALLEL - jobs.filter((item) => item.controller).length
    for (const job of jobs) {
      if (!slots) break
      if (job.state !== 'queued') continue
      slots--
      const controller = new AbortController()
      job.controller = controller
      job.state = job.uploadId ? (job.duplicate ? 'waiting' : 'processing') : 'uploading'
      run(job, controller)
    }
    notify()
  }

  async function run(job, controller) {
    const { signal } = controller
    try {
      let doc
      let retryAfter = 0
      const onProgress = (status) => {
        if (signal.aborted) return
        job.completed = status.processed_chunks
        job.total = status.total_chunks
        notify()
      }
      if (!job.uploadId) {
        let result
        try {
          if (job.reviewed) {
            // 一次确认只发一次文件，网络中断时可继续查回执，不能重发已确认的付费请求。
            const { file, plan } = job
            job.file = job.plan = null
            result = await confirm(file, plan, signal)
          } else {
            result = job.upgradeId
              ? await upgrade(job.upgradeId, job.plan, signal)
              : await upload(job.file, signal, job.keywordOnly)
          }
        } catch (error) {
          if (!error.uploadId || signal.aborted) throw error
          result = { status: 'pending', upload_id: error.uploadId, retryAfter: error.retryAfter, reused: true }
        }
        signal.throwIfAborted()
        if (result.status === 'pending' && result.upload_id) {
          job.uploadId = result.upload_id
          job.duplicate = result.reused && !job.upgradeId
          retryAfter = result.retryAfter
          job.state = job.duplicate ? 'waiting' : 'processing'
          onProgress(result)
        } else {
          doc = result
        }
      }
      if (job.uploadId) {
        const completed = await follow({ uploadId: job.uploadId, retryAfter, signal, onProgress })
        doc = { ...completed, reused: job.duplicate }
      }
      signal.throwIfAborted()
      if (!doc?.id) throw new Error('服务返回异常，请刷新文档列表')
      onDocument(doc)
      job.docId = doc.id
      job.state = doc.reused && !job.upgradeId ? 'reused' : 'done'
      job.message = job.upgradeId ? '语义索引已就绪' : doc.reused ? `内容已存在，已复用「${doc.filename}」的索引。` : '已添加'
      job.file = job.uploadId = job.plan = null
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
    add(files, keywordOnly = false) {
      if (!files.length) return
      jobs = jobs.filter((job) => !job.docId)
      for (const file of files) {
        const message = invalidReason(file)
        jobs.push({
          id: ++sequence, name: file.name, state: message ? 'error' : 'queued',
          message, file: message ? null : file, keywordOnly,
        })
      }
      pump()
    },
    addReviewed(items) {
      if (!items.length) return
      jobs = jobs.filter((job) => !job.docId)
      for (const { file, mode, plan_id, batches } of items) {
        jobs.push({
          id: ++sequence, name: file.name, file, state: 'queued', reviewed: true,
          keywordOnly: mode === 'keyword', plan: { mode, plan_id, batches },
        })
      }
      pump()
    },
    enableSemantic(doc, plan) {
      // 只有刚确认的请求允许发起一次 POST。失败时只能继续查进度或重新确认。
      const related = (job) => job.upgradeId === doc.id
      if (jobs.some((job) => related(job) && (job.controller || job.uploadId || job.state === 'queued'))) return
      jobs = jobs.filter((job) => !related(job))
      jobs.push({ id: ++sequence, name: doc.filename, state: 'queued', upgradeId: doc.id, plan })
      pump()
    },
    restore(pending = []) {
      // 只恢复任务号，不从本地存储读取文件。不要为当前仍在 POST 的同名任务重复订阅。
      for (const task of pending) {
        if (!task.upload_id || jobs.some((j) => j.uploadId === task.upload_id ||
            (task.upgrade_id && j.upgradeId === task.upgrade_id && j.state === 'uploading') ||
            (!task.upgrade_id && j.name === task.filename && j.state === 'uploading'))) continue
        jobs.push({
          id: ++sequence, name: task.filename, uploadId: task.upload_id, state: 'queued',
          upgradeId: task.upgrade_id, duplicate: false, total: task.total_chunks, completed: task.processed_chunks,
        })
      }
      if (pending.length) pump()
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
      if (job?.state !== 'error' || (!job.file && !job.uploadId)) return
      job.state = 'queued'
      job.message = ''
      pump()
    },
    dismiss(id) {
      jobs = jobs.filter((job) => job.id !== id || job.controller)
      notify()
    },
    removed(docId, deleted = false) {
      if (deleted) jobs.filter((job) => job.upgradeId === docId).forEach(stop)
      jobs = jobs.filter((job) => job.docId !== docId && !(deleted && job.upgradeId === docId))
      pump()
    },
    clear() {
      jobs.forEach(stop)
      jobs = []
    },
  }
}
