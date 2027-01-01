import { coverageText, scopeLabel } from '../documentScope'
import { useLayoutEffect } from 'react'
import { ArrowUp, BookOpen, ChevronRight, Square, X } from 'lucide-react'

export default function Composer({
  editor, input, setInput, mode, setMode, streaming, locked, onSend, onStop, library,
}) {
  const { scope, missing, focus, focusLimit, verification, libraryOnly } = library
  const coverage = coverageText(scope, focusLimit)
  useLayoutEffect(() => {
    const el = editor.current
    el.style.height = 'auto'
    el.style.height = `${el.scrollHeight}px`
  }, [input, editor])

  const handleKeyDown = (event) => {
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault()
      onSend()
    }
  }
  return (
    <footer className="shrink-0 px-3 pt-2 pb-4 md:px-4 md:pb-5">
      <div className="mx-auto max-w-3xl rounded-3xl border border-[#3A3A3A] bg-[#2F2F2F] p-2.5 transition-colors focus-within:border-[#525252]">
        {libraryOnly ? (
          <div className="mb-2 rounded-2xl bg-[#242424] px-3 pb-2 text-xs leading-relaxed">
            <div className="flex items-center justify-between gap-2">
              <button type="button" className="inline-flex items-center gap-1.5 py-2 text-[#ECECEC]"
                onClick={() => library.open()} title="查看全部资料">
                <BookOpen className="h-3.5 w-3.5" />仅查全部资料<ChevronRight className="h-3.5 w-3.5" />
              </button>
              <button type="button" title="清除资料范围" onClick={() => library.setScope([])}
                className="shrink-0 rounded-full p-1.5 hover:bg-white/10"><X className="h-3.5 w-3.5" /></button>
            </div>
            <p role="status" className={missing ? 'text-amber-200' : 'text-[#B4B4B4]'}>
              {library.warning || '关闭网页与 MCP。对话模型可见问题、同模式历史和检索结果，检索词可能发送给向量服务。'}
            </p>
          </div>
        ) : scope.length > 0 && (
          <div className="mb-1.5 flex min-w-0 items-center justify-between rounded-2xl bg-[#242424] px-2 text-xs">
            <button
              type="button" title={focus?.mode === 'passages' ? '核对当前选段' : scope.map((d) => d.filename).join('、')}
              onClick={verification.error ? verification.reload :
                focus?.mode === 'passages' && focusLimit ? library.reviewPassages : () => library.open()}
              className={`flex min-w-0 items-center gap-1.5 px-1.5 py-2 text-left ${missing ? 'text-amber-300' : 'text-[#DCDCDC]'}`}
            >
              <BookOpen className="h-3.5 w-3.5 shrink-0" />
              <span className="truncate">
                {verification.pending ? '正在核对所选资料…' : verification.error ? '核对失败，点此重试' : scopeLabel(scope)}
              </span>
              <ChevronRight className="h-3.5 w-3.5 shrink-0" />
            </button>
            {(focus || (focusLimit && !missing)) && (
              <button type="button" className="ml-auto shrink-0 rounded-full bg-[#363636] px-2.5 py-1.5 text-[#DCDCDC] hover:bg-[#484848]"
                onClick={() => {
                  library.setFocus(focus ? undefined : { mode: 'overview' })
                  editor.current?.focus()
                }}>
                {focus ? '切回检索' : '资料概览'}
              </button>
            )}
            <button type="button" title="清除资料范围" onClick={() => library.setScope([])} className="shrink-0 rounded-full p-1.5 hover:bg-white/10">
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        )}
        {coverage && (
          <p role="status" className="mb-1.5 px-2 text-xs leading-relaxed text-[#B4B4B4]">{coverage}</p>
        )}
        <div className="flex items-end gap-1 sm:gap-2">
          <button
            type="button" disabled={locked} title="查看或选择资料" onClick={() => library.open()}
            className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-[#C9C9C9] hover:bg-[#424242] hover:text-white"
          >
            <BookOpen className="h-4.5 w-4.5" />
          </button>
          <textarea
            ref={editor} disabled={locked} rows={1} value={input} onKeyDown={handleKeyDown}
            onChange={(e) => setInput(e.target.value)}
            aria-label="消息" placeholder={libraryOnly ? '向全部资料提问' : focus?.mode === 'chunk' ? '询问这段原文' : focus?.mode === 'passages' ? '询问所选片段' : scope.length ? '向所选资料提问' : '给知识助手发消息'}
            className="max-h-36 min-h-8 min-w-0 flex-1 resize-none bg-transparent px-1 py-1.5 text-sm text-[#ECECEC] placeholder-[#9B9B9B] focus:outline-none"
          />
          <button
            type="button" disabled={streaming}
            onClick={() => setMode((m) => (m === 'fast' ? 'deep' : 'fast'))}
            title="切换快速（deepseek-flash）或深度思考（deepseek-v4-pro）模式"
            className={`h-8 shrink-0 rounded-full border px-2.5 text-xs font-medium transition-colors disabled:opacity-50 ${
              mode === 'deep'
                ? 'border-[#5A5A5A] bg-[#3A3A3A] text-white'
                : 'border-[#444444] text-[#B4B4B4] hover:bg-[#383838] hover:text-[#ECECEC]'
            }`}
          >
            {mode === 'deep' ? '深度 Pro' : '快速 Flash'}
          </button>
          <button
            type="button" onClick={() => streaming ? onStop() : onSend()}
            disabled={!streaming && (locked || !input.trim() || missing)}
            title={streaming ? '停止生成' : '发送'}
            className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-white text-[#171717] transition-colors hover:bg-[#D4D4D4] disabled:cursor-not-allowed disabled:bg-[#424242] disabled:text-[#212121]"
          >
            {streaming ? <Square className="h-3 w-3 fill-current" /> : <ArrowUp className="h-4 w-4" />}
          </button>
        </div>
      </div>
    </footer>
  )
}
