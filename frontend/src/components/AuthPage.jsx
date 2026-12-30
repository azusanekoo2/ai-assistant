import { useEffect, useRef, useState } from 'react'
import { Loader2 } from 'lucide-react'
import { loginUser, registerUser } from '../api/chat'

/** 暗色 ChatGPT 风格登录与注册页（不受浏览器明暗模式影响） */
export default function AuthPage({
  backendStatus, registration, refreshHealth, initialNotice, onRetry, onAuthSuccess,
}) {
  const [mode, setMode] = useState('login')
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [inviteCode, setInviteCode] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState(initialNotice || '')

  const canRegister = registration === 'open' || registration === 'invite'
  const registering = mode === 'register' && canRegister
  const needsInvite = registering && registration === 'invite'
  const active = useRef(true)
  useEffect(() => {
    active.current = true
    return () => { active.current = false }
  }, [])

  useEffect(() => {
    if (!canRegister) setMode('login')
    if (!needsInvite) setInviteCode('')
  }, [canRegister, needsInvite])

  const switchMode = (nextMode) => {
    setMode(nextMode)
    setError('')
    setConfirmPassword('')
    setInviteCode('')
  }

  const handleSubmit = async (e) => {
    e.preventDefault()
    if (submitting) return
    const cleanUser = username.trim()
    if (!cleanUser || !password) {
      setError('请输入用户名和密码')
      return
    }
    if (registering && password !== confirmPassword) {
      setError('两次输入的密码不一致')
      return
    }

    if (needsInvite && !inviteCode.trim()) {
      setError('请输入邀请码')
      return
    }

    setError('')
    setSubmitting(true)
    try {
      const data =
        registering
          ? await registerUser(cleanUser, password, needsInvite ? inviteCode.trim() : undefined)
          : await loginUser(cleanUser, password)
      if (active.current) onAuthSuccess(data)
    } catch (err) {
      if (!active.current) return
      setError(err.message || '操作失败，请重试')
      if (registering && err.status === 403) refreshHealth()
    } finally {
      if (active.current) setSubmitting(false)
    }
  }

  return (
    <div className="flex min-h-screen items-center justify-center bg-[#212121] px-4 py-10 text-[#ECECEC]">
      <div className="w-full max-w-[380px] rounded-2xl border border-[#2F2F2F] bg-[#171717] p-6 sm:p-7">
        <div className="mb-6">
          <h1 className="text-[22px] font-semibold tracking-tight text-[#ECECEC]">
            {!registering ? '登录知识助手' : '创建账号'}
          </h1>
          <p className="mt-1.5 text-xs leading-relaxed text-[#9B9B9B]">
            {!registering
              ? '继续查看你的对话记录与上传文档。'
              : '每个账号的对话与文档资料相互独立。'}
          </p>
        </div>

        {canRegister && (
          <div className="mb-5 grid grid-cols-2 rounded-xl bg-[#212121] p-1 text-sm font-medium">
            <button
              type="button"
              disabled={submitting}
              onClick={() => switchMode('login')}
              className={`rounded-lg py-1.5 transition-colors ${
                !registering
                  ? 'bg-[#2F2F2F] text-[#ECECEC]'
                  : 'text-[#9B9B9B] hover:text-[#ECECEC]'
              }`}
            >
              登录
            </button>
            <button
              type="button"
              disabled={submitting}
              onClick={() => switchMode('register')}
              className={`rounded-lg py-1.5 transition-colors ${
                registering
                  ? 'bg-[#2F2F2F] text-[#ECECEC]'
                  : 'text-[#9B9B9B] hover:text-[#ECECEC]'
              }`}
            >
              注册
            </button>
          </div>
        )}
        {registration === 'closed' && (
          <p className="mb-4 text-xs text-[#B4B4B4]">本站已关闭注册，请使用已有账号登录。</p>
        )}

        {backendStatus === 'offline' && (
          <div className="mb-4 rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-300">
            暂时无法连接服务，请确认后端已启动。
            <button type="button" onClick={refreshHealth} className="ml-2 underline">重新连接</button>
          </div>
        )}

        {error && (
          <div role="alert" className="mb-4 rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-300">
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
                registering ? 'new-password' : 'current-password'
              }
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="至少 6 位"
              className="w-full rounded-lg border border-[#383838] bg-[#212121] px-3 py-2 text-sm text-[#ECECEC] placeholder-[#7A7A7A] transition-colors focus:border-[#6B6B6B] focus:outline-none"
            />
          </div>

          {registering && (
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

          {needsInvite && (
            <div>
              <label htmlFor="auth-invite" className="mb-1.5 block text-xs font-medium text-[#B4B4B4]">
                邀请码
              </label>
              <input
                id="auth-invite"
                type="password"
                autoComplete="off"
                maxLength={128}
                value={inviteCode}
                onChange={(e) => setInviteCode(e.target.value)}
                placeholder="请输入管理员提供的邀请码"
                className="w-full rounded-lg border border-[#383838] bg-[#212121] px-3 py-2 text-sm text-[#ECECEC] placeholder-[#7A7A7A] focus:border-[#6B6B6B] focus:outline-none"
              />
            </div>
          )}

          <button
            type="submit"
            disabled={submitting}
            className="mt-2 flex w-full items-center justify-center gap-2 rounded-lg bg-white px-4 py-2.5 text-sm font-medium text-[#171717] transition-colors hover:bg-[#E2E2E2] disabled:cursor-not-allowed disabled:opacity-50"
          >
            {submitting && <Loader2 className="h-4 w-4 animate-spin" />}
            <span>{!registering ? '登录' : '注册并进入'}</span>
          </button>
        </form>
      </div>
    </div>
  )
}
