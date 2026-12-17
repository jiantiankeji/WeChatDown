import { nextTick } from 'vue'

const core = window.__TAURI__?.core

async function invoke(command, args) {
  try {
    return await core.invoke(command, args)
  } catch (error) {
    throw new Error(String(error))
  }
}

function request(api, payload = {}, method = 'GET') {
  return invoke('request', { api, method, payload })
}

export const getCredentials = () => request('credentials')
export const saveCredentials = (p) => request('credentials', p, 'POST')
export const clearCredentials = () => request('credentials', {}, 'DELETE')
export const getShortcuts = () => request('shortcuts')
export const addShortcut = (p) => request('shortcuts', p, 'POST')
export const deleteShortcut = (id) => request('shortcuts', { id }, 'DELETE')
export const getSettings = () => request('settings')
export const saveSettings = (p) => request('settings', p, 'POST')
export const pickDirectory = (initial) => request('pick-directory', { initial })
export const openFolder = (path) => request('open-folder', { path })
export const getIntegrationSettings = () => request('integrations')
export const saveIntegrationSettings = (p) => request('integrations', p, 'POST')
export const testIntegration = (kind, config) => request('integrations/test', { kind, config })
export const resolveSource = (url) => request('resolve-source', { url })
export const getArticleContent = (url) => request('article-content', { url })
export const previewArticles = (biz, offset = 0) => request('preview', { biz, offset })
export const exportSelected = (articles, root) => request('export-selected', { articles, root })
export const stopTask = (id) => invoke('cancel', { id })

// Install the handler before launching the worker, even for short local tasks.
export function runJob(kind, payload, { onLog, onStatus, onEvent }) {
  const id = crypto.randomUUID()
  const events = new core.Channel()
  let closed = false
  events.onmessage = (item) => {
    if (closed) return
    if (item.type === 'log') onLog?.(item)
    else if (item.type === 'status') onStatus?.(item)
    else onEvent?.(item)
  }
  invoke('run_job', { kind, payload, id, events }).catch((error) => {
    if (closed) return
    onLog?.({ level: 'ERROR', message: error.message })
    onStatus?.({ status: 'failed', stats: { failed: 1 } })
  })
  return { id, close: () => { closed = true } }
}

export async function desktopReady() {
  if (!core) return
  document.addEventListener('click', (event) => {
    const link = event.target.closest('a')
    if (!link || link.getAttribute('href')?.startsWith('#')) return
    event.preventDefault()
    if (link.href.startsWith('https://mp.weixin.qq.com/')) {
      request('open-article', { url: link.href })
    }
  })
  if (await invoke('ready', { checked: false })) {
    const data = await resolveSource('https://mp.weixin.qq.com/s/one\nhttps://mp.weixin.qq.com/s/two')
    if (data.articles?.length !== 2 || !document.querySelector('.download-card')) return
    document.querySelector('.tools-entry')?.click()
    await nextTick()
    await nextTick()
    if (!document.querySelector('.tools-form')) return
    runJob('download', { formats: [] }, {
      onStatus: (item) => {
        if (item.status === 'failed' && item.stats.failed === 1) {
          invoke('ready', { checked: true })
        }
      },
    })
  }
}
