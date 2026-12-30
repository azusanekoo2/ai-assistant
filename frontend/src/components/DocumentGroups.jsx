import { useState } from 'react'
import { ChevronDown, Folders, Loader2, Pencil, Plus, RefreshCw, Trash2, X } from 'lucide-react'
import useDocumentGroups from '../useDocumentGroups'
import { iconButton, Modal, primary } from './LibraryControls'

const textButton = 'inline-flex items-center gap-1.5 rounded-lg px-2.5 py-2 text-xs text-[#D4D4D4] hover:bg-white/10 disabled:cursor-not-allowed disabled:opacity-40'
const labels = { create: '保存为新组', rename: '重命名', replace: '更新组内资料', remove: '删除资料组' }

function FileList({ files }) {
  return files.length ? (
    <ul className="max-h-36 space-y-1 overflow-y-auto text-xs leading-relaxed text-[#B4B4B4]">
      {files.map((file) => <li key={file.id} className="break-all">{file.filename}</li>)}
    </ul>
  ) : (
    <p className="text-xs text-[#B4B4B4]">原资料已删除，可用当前选择更新此组。</p>
  )
}

function GroupAction({ model, current, canSave }) {
  const { action: { group, kind }, edit, execute, busy } = model
  const [name, setName] = useState(group?.name || '')
  const naming = kind === 'rename' || kind === 'create'
  const creating = kind === 'create' || kind === 'replace'
  const removing = kind === 'remove'
  const disabled = busy || (naming && !name.trim()) || (creating && !canSave)
  return (
    <form className="space-y-4 py-1" onSubmit={(e) => {
      e.preventDefault()
      if (!disabled) execute(kind, group, name.trim())
    }}>
      <h3 className="break-all text-[15px] font-medium">{labels[kind]}{group && `「${group.name}」`}</h3>
      {naming && (
        <div>
          <label className="mb-2 block text-xs text-[#B4B4B4]" htmlFor="group-name">资料组名称</label>
          <input id="group-name" className="w-full rounded-xl border border-[#555] bg-[#2F2F2F] px-3 py-2.5 text-sm focus:border-[#AFAFAF] focus:outline-none"
            placeholder="例如 值班手册" maxLength={60} autoFocus value={name}
            onChange={(event) => setName(event.target.value)} disabled={busy} />
        </div>
      )}
      {removing && <p className="text-sm leading-relaxed text-[#D4D4D4]">仅删除该资料组。原文档、索引和历史对话都会保留。</p>}
      {kind === 'replace' && (
        <div className="space-y-1.5">
          <p className="text-xs text-[#D4D4D4]">原来 {group.documents.length} 份</p>
          <FileList files={group.documents} />
          <p className="pt-1 text-xs leading-relaxed text-amber-200">确认后整组替换为当前选择，不会删除原文档。</p>
        </div>
      )}
      {creating && (
        <div className="space-y-1.5">
          <p className="text-xs text-[#D4D4D4]">{canSave ? `当前选择 · ${current.length} 份` : '所选资料已变化，请重新选择。'}</p>
          <FileList files={current} />
        </div>
      )}
      <div className="flex items-center justify-end gap-2 pt-2">
        <button disabled={busy} type="button" className={textButton} onClick={() => edit(null)}>取消</button>
        <button type="submit" disabled={disabled}
          className={removing ? 'rounded-full bg-red-600 px-4 py-2 text-sm disabled:opacity-50' : primary}>
          {removing ? '确认删除组' : kind === 'replace' ? '确认更新' : '保存'}
        </button>
      </div>
    </form>
  )
}

function GroupRow({ group, model, current, canSave }) {
  const [open, setOpen] = useState(false)
  const { busy, edit, execute } = model
  const same = current.length === group.documents.length && current.every((d, i) => d.id === group.documents[i].id)
  return (
    <li className="rounded-2xl border border-[#383838] bg-[#272727] p-2">
      <div className="flex items-center gap-1">
        <button type="button" className="flex min-w-0 flex-1 items-center gap-2 rounded-xl px-2 py-2 text-left hover:bg-white/5"
          aria-expanded={open} aria-label={`查看资料组 ${group.name}`} onClick={() => setOpen(!open)}>
          <ChevronDown className={`h-4 w-4 shrink-0 text-[#B4B4B4] ${open ? 'rotate-180' : ''}`} />
          <span className="min-w-0">
            <span className="block truncate text-sm font-medium" title={group.name}>{group.name}</span>
            <span className="mt-0.5 block text-xs text-[#B4B4B4]">{group.documents.length} 份资料</span>
          </span>
        </button>
        <button type="button" aria-label={`选用资料组 ${group.name}`} disabled={busy || !group.documents.length}
          className="shrink-0 rounded-full border border-[#555] px-3.5 py-1.5 text-xs hover:bg-white/10 disabled:opacity-40"
          onClick={() => execute('choose', group)}>选用</button>
      </div>
      {open && (
        <div className="space-y-2 border-t border-[#3A3A3A] px-2 pt-3">
          <FileList files={group.documents} />
          <div className="flex flex-wrap items-center">
            <button type="button" className={textButton} disabled={busy} onClick={() => edit('rename', group)}>
              <Pencil className="h-3.5 w-3.5" />重命名
            </button>
            <button type="button" className={textButton} disabled={busy || !canSave || same} onClick={() => edit('replace', group)}>
              <RefreshCw className="h-3.5 w-3.5" />用当前选择更新
            </button>
            <button type="button" title="删除资料组" className={`${iconButton} ml-auto hover:text-rose-300`}
              disabled={busy} onClick={() => edit('remove', group)}>
              <Trash2 className="h-4 w-4" />
            </button>
          </div>
        </div>
      )}
    </li>
  )
}

export default function DocumentGroups({ current, canSave, onSelect, onClose, refreshLibrary }) {
  const model = useDocumentGroups({ current, onSelect, refreshLibrary })
  const { busy, error, notice, reload, groups, action, edit } = model
  const close = () => {
    if (!action) onClose()
    else if (!busy) edit(null)
  }
  return (
    <Modal className="w-[480px] max-w-[94vw] rounded-3xl" titleId="groups-title" onClose={close}>
      <div className="flex max-h-[88dvh] flex-col">
        <header className="flex items-center gap-2 border-b border-[#383838] px-4 py-3 sm:px-5">
          <Folders className="h-5 w-5" />
          <h2 id="groups-title" className="text-[22px] font-semibold">资料组</h2>
          {busy && <Loader2 aria-label="处理中" role="status" className="h-4 w-4 animate-spin text-[#B4B4B4]" />}
          <div className="ml-auto flex gap-1">
            {!action && <button type="button" title="刷新资料组" className={iconButton} disabled={busy} onClick={reload}>
              <RefreshCw className="h-4 w-4" />
            </button>}
            <button type="button" title={action ? '取消编辑' : '关闭资料组'} className={iconButton}
              onClick={close} disabled={busy && Boolean(action)}><X className="h-5 w-5" /></button>
          </div>
        </header>
        <div key={action?.kind || 'list'} className="min-h-0 space-y-3 overflow-y-auto px-4 py-4 sm:px-5">
          {error && (
            <p role="alert" className="text-xs leading-relaxed text-amber-200">
              {error} <button type="button" disabled={busy} className="underline" onClick={reload}>刷新列表</button>
            </p>
          )}
          {notice && <p role="status" className="text-xs text-[#D4D4D4]">{notice}</p>}
          {action ? <GroupAction model={model} current={current} canSave={canSave} /> : (
            <>
              <div className="flex items-center gap-3">
                <p className="min-w-0 flex-1 text-xs leading-relaxed text-[#B4B4B4]">
                  {canSave ? `当前勾选 ${current.length} 份资料` : '在列表中勾选资料后即可保存。'}
                </p>
                <button type="button" disabled={busy || !canSave} className={`${primary} shrink-0`} onClick={() => edit('create')}>
                  <Plus className="h-4 w-4" />保存为新组
                </button>
              </div>
              {groups.length > 0 && (
                <p className="text-xs leading-relaxed text-[#B4B4B4]">选用后会替换当前勾选。展开可查看或编辑组内资料。</p>
              )}
              {groups.length ? (
                <ul aria-label="已保存的资料组" className="space-y-2">
                  {groups.map((group) => <GroupRow group={group} model={model} current={current} canSave={canSave} key={group.id} />)}
                </ul>
              ) : !busy && !error && (
                <p className="px-4 py-6 text-center text-sm leading-relaxed text-[#B4B4B4]">
                  还没有资料组。保存常用的资料组合，下次可一并查找或提问。
                </p>
              )}
            </>
          )}
        </div>
      </div>
    </Modal>
  )
}
