/** 后端 API 封装。 */

async function request(path, options = {}) {
  const response = await fetch(path, {
    headers: { 'Content-Type': 'application/json' },
    ...options,
  })
  const data = await response.json().catch(() => ({}))
  if (!response.ok) {
    throw new Error(data.error || `请求失败 (${response.status})`)
  }
  return data
}

export const getHealth = () => request('/api/health')

export const getCredentials = (force = false) =>
  request(`/api/credentials${force ? '?refresh=1' : ''}`)

export const startCredentialRefresh = (biz = '') =>
  request('/api/credentials/refresh', {
    method: 'POST',
    body: JSON.stringify({ biz }),
  })

export const saveCredentials = (payload) =>
  request('/api/credentials', { method: 'POST', body: JSON.stringify(payload) })

export const clearCredentials = () => request('/api/credentials', { method: 'DELETE' })

export const classifyLinks = (links) =>
  request('/api/classify', {
    method: 'POST',
    body: JSON.stringify({ links }),
  })

export const startTask = (payload) =>
  request('/api/download', {
    method: 'POST',
    body: JSON.stringify(payload),
  })

export const ragExport = (payload = {}) =>
  request('/api/rag-export', {
    method: 'POST',
    body: JSON.stringify(payload),
  })

export const startMonitor = (payload = {}) =>
  request('/api/monitor', {
    method: 'POST',
    body: JSON.stringify(payload),
  })

/** 仅把本地已下载文章补录到数据库，不触发下载。 */
export const startSyncDb = (payload = {}) =>
  request('/api/sync-db', {
    method: 'POST',
    body: JSON.stringify(payload),
  })

export const stopTask = (taskId) =>
  request(`/api/stop/${taskId}`, { method: 'POST' })

export const openFolder = (path) =>
  request('/api/open-folder', {
    method: 'POST',
    body: JSON.stringify({ path }),
  })

export const getShortcuts = () => request('/api/shortcuts')

export const getSettings = () => request('/api/settings')

export const pickDirectory = (initial = '') =>
  request('/api/pick-directory', {
    method: 'POST',
    body: JSON.stringify({ initial }),
  })

export const saveSettings = (payload) =>
  request('/api/settings', { method: 'POST', body: JSON.stringify(payload) })

export const getIntegrationSettings = () => request('/api/integrations')

export const saveIntegrationSettings = (payload) =>
  request('/api/integrations', { method: 'POST', body: JSON.stringify(payload) })

export const testIntegration = (kind, config) =>
  request('/api/integrations/test', {
    method: 'POST',
    body: JSON.stringify({ kind, config }),
  })

export const previewArticles = (biz, offset = 0) =>
  request('/api/preview', {
    method: 'POST',
    body: JSON.stringify({ biz, offset }),
  })

export const resolveSource = (url) =>
  request('/api/resolve-source', {
    method: 'POST',
    body: JSON.stringify({ url }),
  })

export const getArticleContent = (url) =>
  request('/api/article-content', {
    method: 'POST',
    body: JSON.stringify({ url }),
  })

export const exportSelected = (articles, name = '选中文章') =>
  request('/api/export-selected', {
    method: 'POST',
    body: JSON.stringify({ articles, name }),
  })

export const addShortcut = (payload) =>
  request('/api/shortcuts', {
    method: 'POST',
    body: JSON.stringify(payload),
  })

export const deleteShortcut = (id) =>
  request(`/api/shortcuts/${id}`, { method: 'DELETE' })

/**
 * 订阅任务事件流。
 * @returns {() => void} 取消订阅
 */
export function streamTask(taskId, { onLog, onStatus, onEvent } = {}) {
  const source = new EventSource(`/api/stream/${taskId}`)
  source.onmessage = (event) => {
    let item
    try {
      item = JSON.parse(event.data)
    } catch {
      return
    }
    if (item.type === 'log') {
      onLog?.(item)
    } else if (item.type === 'status') {
      onStatus?.(item)
    } else {
      onEvent?.(item)
    }
  }
  source.onerror = () => {
    /* 任务结束后由 onStatus 关闭；这里保持连接等待浏览器重连 */
  }
  return () => source.close()
}
