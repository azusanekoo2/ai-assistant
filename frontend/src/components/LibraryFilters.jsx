import { useState } from 'react'
import { ListFilter, X } from 'lucide-react'
import { iconButton, Modal, primary, SearchField } from './LibraryControls'

const choices = (formats) => [
  ['search_in', '搜索范围', [['', '文件名和正文'], ['filename', '仅文件名'], ['content', '仅正文']]],
  ['file_type', '文件类型', [['', '全部类型'], ...formats.types]],
  ['index_mode', '索引方式', [['', '全部方式'], ['keyword', '仅关键词'], ['hybrid', '语义和关键词']]],
  ['saved', '收藏状态', [['', '全部资料'], ['bookmarks', '有收藏'], ['notes', '有备注']]],
]

function FilterDialog({ options, filters, onApply, onClose }) {
  const [draft, setDraft] = useState(filters)
  const set = (key, value) => {
    const updated = { ...draft }
    if (value) updated[key] = value
    else delete updated[key]
    setDraft(updated)
  }
  return (
    <Modal className="w-[360px] max-w-[94vw] rounded-2xl" titleId="catalog-filter-title" onClose={onClose}>
      <form onSubmit={(event) => { event.preventDefault(); onApply(draft); onClose() }}
        className="max-h-[92dvh] space-y-4 overflow-y-auto px-5 py-4">
        <div className="flex items-center justify-between">
          <h3 id="catalog-filter-title" className="text-lg font-semibold">筛选资料</h3>
          <button className={iconButton} type="button" aria-label="关闭筛选" onClick={onClose}>
            <X className="h-4 w-4" />
          </button>
        </div>
        {options.map(([key, label, values]) => (
          <label className="flex items-center gap-4 text-sm" key={key}>
            <span className="shrink-0 text-[#D4D4D4]">{label}</span>
            <select value={draft[key] || ''} onChange={(e) => set(key, e.target.value)}
              className="min-w-0 flex-1 rounded-lg border border-[#515151] bg-[#282828] px-2.5 py-2 text-[#ECECEC]">
              {values.map(([value, text]) => <option key={value} value={value}>{text}</option>)}
            </select>
          </label>
        ))}
        <p className="text-xs leading-relaxed text-[#B4B4B4]">只筛选资料列表。已选的提问范围会保留，搜索不会读取私人备注内容。</p>
        <div className="flex items-center justify-between">
          <button type="button" onClick={() => setDraft({})} className="p-2 text-sm text-[#D4D4D4] hover:text-white">重置</button>
          <button type="submit" className={primary}>应用筛选</button>
        </div>
      </form>
    </Modal>
  )
}

export default function LibraryFilters({ formats, value, onChange, enabled, filters, apply }) {
  const [open, setOpen] = useState(false)
  const options = choices(formats)
  const labels = options.flatMap(([key, , values]) => values.filter(([v]) => v && filters[key] === v).map(([, s]) => s))
  const placeholder = { filename: '搜索文件名', content: '搜索正文' }[filters.search_in] || '搜索文件名或正文'
  return (
    <>
      <div className="flex items-center gap-2">
        <div className="min-w-0 flex-1">
          <SearchField value={value} onChange={onChange} label={placeholder} />
        </div>
        {enabled && (
          <button type="button" onClick={() => setOpen(true)} title="筛选资料" aria-label="筛选资料"
            aria-haspopup="dialog" className={`${iconButton} border p-2.5 ${labels.length
              ? 'border-[#858585] bg-[#393939] text-white' : 'border-[#383838]'}`}>
            <ListFilter className="h-4 w-4" />
          </button>
        )}
      </div>
      {enabled && labels.length > 0 && (
        <div className="mt-2 flex items-center gap-1 rounded-lg bg-[#333] px-2 text-xs text-[#DCDCDC]">
          <button type="button" className="min-w-0 flex-1 truncate py-2 text-left" title={labels.join(' · ')}
            onClick={() => setOpen(true)}>{labels.join(' · ')}</button>
          <button type="button" className="rounded-md p-1.5 hover:bg-white/10" aria-label="清除筛选"
            onClick={() => apply({})}><X className="h-3.5 w-3.5" /></button>
        </div>
      )}
      {open && <FilterDialog filters={filters} options={options} onApply={apply} onClose={() => setOpen(false)} />}
    </>
  )
}
