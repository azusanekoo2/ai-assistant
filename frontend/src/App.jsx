import { useEffect, useRef, useState } from 'react'
import { Loader2 } from 'lucide-react'
import { checkBackendHealth, fetchCurrentUser, fetchSessionMessages, fetchSessions } from './api/chat'
import { fetchLibrary } from './api/documents'
import {
  bindIdentity, getStoredToken, setStoredToken, setUnauthorizedHandler, TOKEN_STORAGE_KEY,
} from './api/http'
import AuthPage from './components/AuthPage'
import Workspace from './Workspace'

export default function App() {
  const [checking, setChecking] = useState(true)
  const [notice, setNotice] = useState('')
  const [account, setAccount] = useState(null)
  const [backendInfo, setBackendInfo] = useState({ status: 'checking' })
  const version = useRef(0)
  const healthVersion = useRef(0)

  const loadHealth = async () => {
    const request = ++healthVersion.current
    try {
      const health = await checkBackendHealth()
      if (request !== healthVersion.current) return
      setBackendInfo({
        registration: health.registration ?? 'open',
        status: health.key_configured ? 'ok' : 'no_key',
        model: health.model || 'deepseek-chat',
        maxSelected: health.max_selected_documents,
        focusLimit: health.max_focus_excerpts,
        embeddingConfigured: Boolean(health.embedding_configured),
        keywordImport: Boolean(health.keyword_import),
        passageSearch: Boolean(health.passage_search),
        documentGroups: Boolean(health.document_groups),
        bookmarks: Boolean(health.bookmarks),
        documentComparison: Boolean(health.document_comparison),
        sessionManagement: Boolean(health.session_management),
        sessionExport: Boolean(health.session_export),
        embeddingModel: health.embedding_model || '',
      })
    } catch {
      if (request === healthVersion.current) setBackendInfo({ status: 'offline' })
    }
  }

  const closeWorkspace = (detail = '') => {
    version.current++
    setAccount(null)
    setNotice(detail)
    setChecking(false)
    loadHealth()
  }

  const logout = () => {
    setStoredToken('')
    closeWorkspace()
  }

  // 每个登录周期挂载全新的工作区。旧请求即使晚到也无法修改新账号状态。
  const load = async (identity, loginData) => {
    const key = ++version.current
    setAccount(null)
    setChecking(true)
    setNotice('')
    loadHealth()
    if (!getStoredToken()) {
      setChecking(false)
      return
    }
    try {
      const [me, sessions, library] = await Promise.all([
        loginData || fetchCurrentUser(), fetchSessions(), fetchLibrary(),
      ])
      identity.throwIfAborted()
      let history
      let available = sessions
      while (available.length) {
        try {
          history = await fetchSessionMessages(available[0].id, identity)
          break
        } catch (err) {
          if (err.status !== 404) throw err
          available = available.slice(1)
        }
      }
      identity.throwIfAborted()
      if (key === version.current) {
        setAccount({
          key, identity, user: me.user, usage: me.usage, ...library,
          sessions: available, beforeId: history?.before_id,
          messages: history?.messages || [],
        })
      }
    } catch (error) {
      if (!identity.aborted && key === version.current) {
        setNotice('工作区加载失败，请检查网络后重试')
      }
    } finally {
      if (key === version.current) setChecking(false)
    }
  }

  const restore = () => load(bindIdentity(getStoredToken()))
  useEffect(() => {
    const onStorage = (event) => {
      if (event.storageArea === localStorage && (!event.key || event.key === TOKEN_STORAGE_KEY)) {
        restore()
      }
    }
    setUnauthorizedHandler(closeWorkspace)
    window.addEventListener('storage', onStorage)
    restore()
    return () => {
      version.current++
      healthVersion.current++
      bindIdentity('')
      window.removeEventListener('storage', onStorage)
      setUnauthorizedHandler(null)
    }
  }, [])

  if (checking) {
    return (
      <div className="flex h-dvh items-center justify-center bg-[#212121] text-sm text-[#9B9B9B]">
        <Loader2 className="mr-2 h-4 w-4 animate-spin text-[#ECECEC]" />
        <span>正在加载</span>
      </div>
    )
  }
  if (!account) {
    return (
      <AuthPage
        key={version.current}
        backendStatus={backendInfo.status}
        registration={backendInfo.registration}
        refreshHealth={loadHealth}
        initialNotice={notice}
        onRetry={getStoredToken() ? restore : null}
        onAuthSuccess={(data) => load(setStoredToken(data.token), data)}
      />
    )
  }
  return (
    <Workspace
      key={account.key}
      initial={account}
      backendInfo={backendInfo}
      handleRefresh={loadHealth}
      handleLogout={logout}
    />
  )
}
