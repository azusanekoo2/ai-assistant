import test from 'node:test'
import assert from 'node:assert/strict'
import { maxFileBytes } from '../src/documentFormats.js'
import { draftBody, draftDocument, draftFilename } from '../src/textDraft.js'

test('名称与选择的格式组成文件名，自动避免重复扩展名', () => {
  for (const [title, format, name] of [
    ['  工作手册  ', 'txt', '工作手册.txt'], ['🧾.TXT', 'md', '🧾.md'],
    ['1.2.3.md', 'md', '1.2.3.md'], ['文档.MD ', 'txt', '文档.txt'],
  ]) assert.deepEqual(draftFilename(title, format), { name })
})

test('名称不接受路径、控制字符、空名称、陌生格式或超过 180 个 Unicode 字符', () => {
  for (const title of [' ', '.txt', '... .md', '../非法', 'C:\\非法', '名\r字', '名"字', '\u202eabc', '名\udfff', '😊'.repeat(177)]) {
    assert.ok(draftFilename(title, 'txt').error)
  }
  assert.equal(draftFilename('😊'.repeat(176), 'txt').name, '😊'.repeat(176) + '.txt')
  assert.equal(draftFilename('😊'.repeat(177), 'md').name, '😊'.repeat(177) + '.md')
  assert.ok(draftFilename('name', 'html').error)
})

test('正文逐字保留换行、空白和 Unicode，文件使用 UTF-8 字节', async () => {
  const text = '  # 开会📝\n\n- 事项一\t**成本**\n'
  const body = draftBody(text)
  for (const ext of ['md', 'txt']) {
    const { file } = draftDocument('决议', ext, body)
    assert.equal(file.name, '决议.' + ext)
    assert.equal(file.size, Buffer.byteLength(text))
    assert.equal(file.type, ext === 'md' ? 'text/markdown' : 'text/plain')
    assert.equal(await file.text(), text)
  }
})

test('空正文、无效码元或大小超限无法创建文件，不静默替换文字', () => {
  for (const text of ['\n ', '\ufeff', '\0a', 'x\uDFFF', '\uD800!', '一'.repeat(Math.ceil(maxFileBytes / 3)), 'a'.repeat(maxFileBytes + 1)]) {
    const body = draftBody(text)
    assert.ok(body.error)
    assert.equal(draftDocument('资料', 'txt', body).file, undefined)
  }
  const body = draftBody('😀'.repeat(maxFileBytes / 4))
  assert.equal(body.blob.size, maxFileBytes)
  assert.equal(draftDocument('', 'txt', body).file, undefined)
})
