import assert from 'node:assert/strict'
import test from 'node:test'
import { externalUrl } from '../src/externalLinks.js'

test('outside links use explicit web URLs and the actual destination', () => {
  const link = externalUrl('HTTPS://Example.org:8443/一张图片.png?i=abc#title')
  assert.equal(link.host, 'example.org:8443')
  assert.equal(link.search, '?i=abc')
  assert.ok(link.href.startsWith('https://example.org:8443/'))
  assert.equal(externalUrl('http://example.org').protocol, 'http:')
})

test('relative, malformed, credentials and non-web formats never become image or link requests', () => {
  for (const raw of [
    'https://', 'https:///thing', '/api/documents', './mark', '//example.org', 'javascript:alert(1)',
    'file:///photo.png', 'data:image/png,example', 'mailto:a@example.org', 'https://exa\nmple.org',
    'https://name:secret@example.com/', 'https://other@example.com', 'https://a\\example.org', '', undefined, {},
  ]) assert.equal(externalUrl(raw), null, String(raw))
})
