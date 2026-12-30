import { authJson } from './http.js'

const route = '/api/document-groups'
const groupPath = (group) => `${route}/${encodeURIComponent(group.id)}`
const versioned = (group) => `${groupPath(group)}?revision=${encodeURIComponent(group.revision)}`

function request(path, method, signal, body) {
  return authJson(path, '资料组操作失败，请刷新重试', {
    method, cache: 'no-store', signal: AbortSignal.any([signal, AbortSignal.timeout(15_000)]),
    ...(body && { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
  })
}

export const listGroups = (signal) => request(route, 'GET', signal)
export const loadGroup = (group, signal) => request(versioned(group), 'GET', signal)
export const createGroup = (name, ids, signal) => request(route, 'POST', signal, { name, document_ids: ids })
export const updateGroup = (group, changes, signal) => request(groupPath(group), 'PATCH', signal, {
  name: changes.name, document_ids: changes.ids, revision: group.revision,
})
export const deleteGroup = (group, signal) => request(versioned(group), 'DELETE', signal)
