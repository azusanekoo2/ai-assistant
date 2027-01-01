import { useCallback, useState } from 'react'
import { streamChat, submitApprovalDecision } from './api/chat'
import { frameBuffer } from './frameBuffer'

function resolve(approval, result) {
  if (approval?.approval_id !== result.approval_id) return approval
  return { ...approval, ...result, status: 'resolved' }
}

/** 本轮输出只写入该轮回答，切走会话后迟到的响应无法覆盖新消息。 */
export default function useChatTurn({ history, library, streamRef, mode, onSession, onUsage, onSettled }) {
  const [streaming, setStreaming] = useState(false)
  const { setMessages, setInput } = history

  const approve = useCallback(async (approvalId, approved) => {
    const result = await submitApprovalDecision(approvalId, approved)
    setMessages((prev) => prev.map((msg) =>
      msg.pendingApproval?.approval_id === approvalId && msg.pendingApproval.status === 'pending'
        ? { ...msg, pendingApproval: resolve(msg.pendingApproval, result) }
        : msg,
    ))
  }, [setMessages])

  const send = async (overrideText) => {
    const text = (overrideText ?? history.input).trim()
    if (!text || streamRef.current || history.targetId || history.state !== 'ready' || library.missing) return
    const controller = new AbortController()
    streamRef.current = controller
    const stamp = Date.now()
    const promptId = `u-${stamp}`
    const replyId = `a-${stamp}`
    history.toBottom()
    setMessages((prev) => [
      ...prev,
      { id: promptId, role: 'user', content: text, document_scope: library.scope,
        trace: library.libraryOnly ? { library_only: true } : null },
      { id: replyId, role: 'assistant', content: '', sources: [], streaming: true, promptId },
    ])
    setInput('')
    setStreaming(true)

    const update = (change) => {
      setMessages((prev) => prev.map((msg) => msg.id !== replyId ? msg : {
        ...msg, ...(typeof change === 'function' ? change(msg) : change),
      }))
    }
    const chunks = frameBuffer((part) => {
      update((msg) => ({ content: msg.content + part, toolStatus: null }))
    })
    let finishStatus
    let errorMessage
    let accepted = false
    try {
      await streamChat({
        sessionId: history.currentSession?.id,
        message: text,
        mode,
        libraryOnly: library.libraryOnly,
        documentFocus: library.focus,
        documentIds: library.scope.length ? library.scope.map((d) => d.id) : undefined,
        signal: controller.signal,
        onSession: (session) => {
          accepted = true
          history.acceptSession(session)
          onSession(session)
        },
        onToolEvent: (event) => {
          chunks.flush()
          update({ toolStatus: event.status === 'calling' ? event : null })
        },
        onApprovalRequest: (req) => {
          chunks.flush()
          update({ pendingApproval: { ...req, status: 'pending' } })
        },
        onApprovalResult: (result) => update((msg) => ({
          pendingApproval: resolve(msg.pendingApproval, result),
        })),
        onTrace: (trace) => update({ trace }),
        onSources: (sources) => update({ sources }),
        onUsage: (total, turn) => {
          onUsage(total)
          if (turn) update({
            prompt_tokens: turn.prompt_tokens || 0, completion_tokens: turn.completion_tokens || 0,
          })
        },
        onChunk: chunks.append,
      })
    } catch (err) {
      if (controller.signal.aborted || err.name === 'AbortError') {
        finishStatus = 'stopped'
      } else {
        finishStatus = 'failed'
        errorMessage = err instanceof TypeError ? '网络连接中断，请检查后再试' : err.message
        if ((err.status === 404 && library.scope.length) || (err.status === 409 && library.libraryOnly)) library.refresh()
        if (!accepted) setInput((draft) => draft || text)
      }
    } finally {
      chunks.flush()
      update((msg) => ({
        streaming: false, finishStatus, errorMessage, toolStatus: null,
        pendingApproval: msg.pendingApproval?.status === 'pending'
          ? { ...msg.pendingApproval, status: 'closed' } : msg.pendingApproval,
      }))
      if (accepted) onSettled()
      if (streamRef.current === controller) {
        streamRef.current = null
        setStreaming(false)
      }
    }
  }
  return { streaming, send, approve, stop: () => streamRef.current?.abort() }
}
