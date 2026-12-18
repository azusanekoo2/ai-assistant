import { useState } from 'react'
import { Loader2, Lock, User } from 'lucide-react'
import { loginUser, registerUser } from '../api/chat'

/** 阶段 4 登录与注册页面：延续暖白极简风格，支持移动端自适应 */
export default function AuthPage({ backendStatus, initialNotice, onAuthSuccess }) {
  const [mode, setMode] = useState('login') // 'login' | 'register'
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState(initialNotice || '')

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
      onAuthSuccess(data)
    } catch (err) {
      setError(err.message || '操作失败，请重试')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="flex min-h-screen items-center justify-center bg-[#F8F7F4] px-4 py-8 text-[#1C1B18]">
      <div className="w-full max-w-sm rounded-2xl border border-[#E7E4DC] bg-white p-6 shadow-xs sm:p-7">
        <div className="mb-6 text-center">
          <span className="inline-block rounded-full border border-[#E2DFD7] bg-[#FAF9F6] px-2.5 py-0.5 text-[11px] text-[#6B675E]">
            个人 AI 知识助手 · Multi-User RAG
          </span>
          <h1 className="mt-3 text-xl font-semibold tracking-tight text-[#1C1B18]">
            {mode === 'login' ? '欢迎回来' : '创建你的专属空间'}
          </h1>
          <p className="mt-1 text-xs leading-relaxed text-[#7A756B]">
            {mode === 'login'
              ? '登录后继续你的历史对话与个人知识库'
              : '每位用户的聊天记录与上传文档相互独立隔离'}
          </p>
        </div>

        {/* 登录 / 注册切换 */}
        <div className="mb-5 grid grid-cols-2 rounded-xl bg-[#F2F0EA] p-1 text-xs font-medium">
          <button
            type="button"
            onClick={() => switchMode('login')}
            className={`rounded-lg py-1.5 transition ${
              mode === 'login'
                ? 'bg-white text-[#1C1B18] shadow-2xs'
                : 'text-[#6B675E] hover:text-[#1C1B18]'
            }`}
          >
            登录
          </button>
          <button
            type="button"
            onClick={() => switchMode('register')}
            className={`rounded-lg py-1.5 transition ${
              mode === 'register'
                ? 'bg-white text-[#1C1B18] shadow-2xs'
                : 'text-[#6B675E] hover:text-[#1C1B18]'
            }`}
          >
            注册新账号
          </button>
        </div>

        {backendStatus === 'offline' && (
          <div className="mb-4 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-xs leading-relaxed text-amber-800">
            暂时无法连接后端服务，请确认后端已启动。
          </div>
        )}

        {error && (
          <div className="mb-4 rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-xs leading-relaxed text-rose-700">
            {error}
          </div>
        )}

        <form onSubmit={handleSubmit} className="flex flex-col gap-3.5">
          <div>
            <label className="mb-1.5 block text-xs font-medium text-[#44413A]">
              用户名
            </label>
            <div className="flex items-center gap-2 rounded-xl border border-[#DCD8CE] bg-[#FAF9F6] px-3 py-2 focus-within:border-[#8C877D] focus-within:bg-white">
              <User className="h-4 w-4 shrink-0 text-[#8C877D]" />
              <input
                type="text"
                autoComplete="username"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                placeholder="3~24 位字母、数字、下划线或中文"
                className="w-full bg-transparent text-sm text-[#1C1B18] placeholder-[#A49F95] focus:outline-none"
              />
            </div>
          </div>

          <div>
            <label className="mb-1.5 block text-xs font-medium text-[#44413A]">
              密码
            </label>
            <div className="flex items-center gap-2 rounded-xl border border-[#DCD8CE] bg-[#FAF9F6] px-3 py-2 focus-within:border-[#8C877D] focus-within:bg-white">
              <Lock className="h-4 w-4 shrink-0 text-[#8C877D]" />
              <input
                type="password"
                autoComplete={
                  mode === 'register' ? 'new-password' : 'current-password'
                }
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="至少 6 位字符"
                className="w-full bg-transparent text-sm text-[#1C1B18] placeholder-[#A49F95] focus:outline-none"
              />
            </div>
          </div>

          {mode === 'register' && (
            <div>
              <label className="mb-1.5 block text-xs font-medium text-[#44413A]">
                确认密码
              </label>
              <div className="flex items-center gap-2 rounded-xl border border-[#DCD8CE] bg-[#FAF9F6] px-3 py-2 focus-within:border-[#8C877D] focus-within:bg-white">
                <Lock className="h-4 w-4 shrink-0 text-[#8C877D]" />
                <input
                  type="password"
                  autoComplete="new-password"
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                  placeholder="再次输入密码"
                  className="w-full bg-transparent text-sm text-[#1C1B18] placeholder-[#A49F95] focus:outline-none"
                />
              </div>
            </div>
          )}

          <button
            type="submit"
            disabled={submitting}
            className="mt-2 flex w-full items-center justify-center gap-2 rounded-xl bg-[#1C1B18] px-4 py-2.5 text-sm font-medium text-[#F8F7F4] transition hover:bg-[#35332E] disabled:cursor-not-allowed disabled:opacity-60"
          >
            {submitting && <Loader2 className="h-4 w-4 animate-spin" />}
            <span>{mode === 'login' ? '登录进入' : '注册并进入'}</span>
          </button>
        </form>
      </div>
    </div>
  )
}
