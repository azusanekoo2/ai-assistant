import { useEffect, useRef, useState } from 'react'
import { Loader2 } from 'lucide-react'
import { loginUser, registerUser } from '../api/chat'

/** 暗色 ChatGPT 风格登录与注册页（不受浏览器明暗模式影响） */
export default function AuthPage({ backendStatus, initialNotice, onRetry, onAuthSuccess }) {
  const [mode, setMode] = useState('login')
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState(initialNotice || '')

  const active = useRef(true)
  useEffect(() => {
    active.current = true
    return () => { active.current = false }
  }, [])

  const switchMode = (nextMode) => {
    setMode(nextMode)
    setError('')
    setConfirmPassword('')
  }

  const handleSubmit = async (e) => {
    e.preventDefault()
    const cleanUser = username.trim()
    if (!cleanUser || !password) {
      setError('请输入用户名和密码')
      return
    }
    if (mode === 'register' && password !== confirmPassword) {
      setError('两次输入的密码不一致')
      return
    }

    setError('')
    setSubmitting(true)
    try {
      const data =
        mode === 'register'
          ? await registerUser(cleanUser, password)
          : await loginUser(cleanUser, password)
      if (active.current) onAuthSuccess(data)
    } catch (err) {
      setError(err.message || '操作失败，请重试')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="flex min-h-screen items-center justify-center bg-[#212121] px-4 py-10 text-[#ECECEC]">
      <div className="w-full max-w-[380px] rounded-2xl border border-[#2F2F2F] bg-[#171717] p-6 sm:p-7">
        <div className="mb-6">
          <h1 className="text-[22px] font-semibold tracking-tight text-[#ECECEC]">
            {mode === 'login' ? '登录知识助手' : '创建账号'}
          </h1>
          <p className="mt-1.5 text-xs leading-relaxed text-[#9B9B9B]">
            {mode === 'login'
              ? '继续查看你的对话记录与上传文档。'
              : '每个账号的对话与文档资料相互独立。'}
          </p>
        </div>

        <div className="mb-5 grid grid-cols-2 rounded-xl bg-[#212121] p-1 text-sm font-medium">
          <button
            type="button"
            onClick={() => switchMode('login')}
            className={`rounded-lg py-1.5 transition-colors ${
              mode === 'login'
                ? 'bg-[#2F2F2F] text-[#ECECEC]'
                : 'text-[#9B9B9B] hover:text-[#ECECEC]'
            }`}
          >
            登录
          </button>
          <button
            type="button"
            onClick={() => switchMode('register')}
            className={`rounded-lg py-1.5 transition-colors ${
              mode === 'register'
                ? 'bg-[#2F2F2F] text-[#ECECEC]'
                : 'text-[#9B9B9B] hover:text-[#ECECEC]'
            }`}
          >
            注册
          </button>
        </div>

        {backendStatus === 'offline' && (
          <div className="mb-4 rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-300">
            暂时无法连接服务，请确认后端已启动。
          </div>
        )}

        {error && (
          <div className="mb-4 rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-300">
            {error}
            {onRetry && <button className="ml-2 underline" type="button" onClick={onRetry}>重试</button>}
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label
              htmlFor="auth-username"
              className="mb-1.5 block text-xs font-medium text-[#B4B4B4]"
            >
              用户名
            </label>
            <input
              id="auth-username"
              type="text"
              autoComplete="username"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              placeholder="3 至 24 位字母、数字、下划线或中文"
              className="w-full rounded-lg border border-[#383838] bg-[#212121] px-3 py-2 text-sm text-[#ECECEC] placeholder-[#7A7A7A] transition-colors focus:border-[#6B6B6B] focus:outline-none"
            />
          </div>

          <div>
            <label
              htmlFor="auth-password"
              className="mb-1.5 block text-xs font-medium text-[#B4B4B4]"
            >
              密码
            </label>
            <input
              id="auth-password"
              type="password"
              autoComplete={
                mode === 'register' ? 'new-password' : 'current-password'
              }
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="至少 6 位"
              className="w-full rounded-lg border border-[#383838] bg-[#212121] px-3 py-2 text-sm text-[#ECECEC] placeholder-[#7A7A7A] transition-colors focus:border-[#6B6B6B] focus:outline-none"
            />
          </div>

          {mode === 'register' && (
            <div>
              <label
                htmlFor="auth-confirm"
                className="mb-1.5 block text-xs font-medium text-[#B4B4B4]"
              >
                确认密码
              </label>
              <input
                id="auth-confirm"
                type="password"
                autoComplete="new-password"
                value={confirmPassword}
                onChange={(e) => setConfirmPassword(e.target.value)}
                placeholder="再次输入密码"
                className="w-full rounded-lg border border-[#383838] bg-[#212121] px-3 py-2 text-sm text-[#ECECEC] placeholder-[#7A7A7A] transition-colors focus:border-[#6B6B6B] focus:outline-none"
              />
            </div>
          )}

          <button
            type="submit"
            disabled={submitting}
            className="mt-2 flex w-full items-center justify-center gap-2 rounded-lg bg-white px-4 py-2.5 text-sm font-medium text-[#171717] transition-colors hover:bg-[#E2E2E2] disabled:cursor-not-allowed disabled:opacity-50"
          >
            {submitting && <Loader2 className="h-4 w-4 animate-spin" />}
            <span>{mode === 'login' ? '登录' : '注册并进入'}</span>
          </button>
        </form>
      </div>
    </div>
  )
}
