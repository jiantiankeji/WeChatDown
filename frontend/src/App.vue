<script setup>
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Box, Document, Grid, Key, Moon, Refresh, Setting, Sunny } from '@element-plus/icons-vue'
import CredentialDialog from './components/CredentialDialog.vue'
import DownloadPanel from './components/DownloadPanel.vue'
import IntegrationSettingsDialog from './components/IntegrationSettingsDialog.vue'
import LogPanel from './components/LogPanel.vue'
import PreviewPanel from './components/PreviewPanel.vue'
import TaskForm from './components/TaskForm.vue'
import { useTask } from './composables/useTask'
import { getCredentials, openFolder, runJob } from './lib/api'

const creds = ref({ loading: true, found: false, manual: false })
const outDir = ref('downloads')
const uiError = ref('')
const theme = ref('light')
const credDialogOpen = ref(false)
const integrationSettingsOpen = ref(false)
const source = ref(null)
const selectedArticles = ref([])
const composer = ref(null)
const download = ref(null)

const {
  status,
  kind: taskKind,
  statusText,
  running,
  finished,
  elapsed,
  stats,
  logs,
  error,
  result,
  start,
  startSyncDb,
  run,
  startRagExport,
  stop,
  clearLogs,
  appendLog,
} = useTask()

let closeCredentialStream = null

function applyTheme(value) {
  theme.value = value
  const root = document.documentElement
  root.dataset.theme = value
  root.classList.toggle('dark', value === 'dark')
  try {
    localStorage.setItem('wechat-dl-theme', value)
  } catch {
    /* 忽略 */
  }
}

function toggleTheme() {
  applyTheme(theme.value === 'dark' ? 'light' : 'dark')
}

async function refreshCreds(force = false) {
  if (force && creds.value.loading) return
  creds.value = { ...creds.value, loading: true }
  if (force) {
    closeCredentialStream?.()
    appendLog({ level: 'INFO', message: '开始刷新凭据…' })
    try {
      const task = runJob('credentials/refresh', { biz: source.value?.biz || '' }, {
        onLog: appendLog,
        onEvent: (event) => {
          if (event.type !== 'credential_result') return
          const { candidates, error: scanError, ...credentialState } = event
          creds.value = { ...credentialState, loading: true }
          if (scanError) appendLog({ level: 'ERROR', message: scanError })
          if (candidates?.length) {
            appendLog({ level: 'INFO', message: `候选凭据列表：${candidates.length} 个（详细状态见上方逐项日志）` })
          }
        },
        onStatus: (event) => {
          creds.value = { ...creds.value, loading: false }
          if (event.status === 'failed') {
            appendLog({ level: 'ERROR', message: '凭据刷新任务异常结束' })
          }
          closeCredentialStream?.()
          closeCredentialStream = null
        },
      })
      closeCredentialStream = task.close
    } catch (exc) {
      creds.value = { ...creds.value, loading: false }
      appendLog({ level: 'ERROR', message: `无法启动凭据刷新：${exc.message}` })
    }
    return
  }
  try {
    const data = await getCredentials(force)
    creds.value = { ...data, loading: false }
  } catch {
    creds.value = { loading: false, found: false, manual: false }
  }
}

function onCredSaved(data) {
  creds.value = { ...data, loading: false }
  credDialogOpen.value = false
}

function onSubmit(payload) {
  uiError.value = ''
  outDir.value = payload.out || 'downloads'
  start(payload)
}

function onTool(kind, payload) {
  uiError.value = ''
  outDir.value = payload.root || 'downloads'
  run(kind, payload)
}

function onSyncDb(root = '') {
  uiError.value = ''
  integrationSettingsOpen.value = false
  outDir.value = root || 'downloads'
  startSyncDb({ root })
}

function onRagExport(payload) {
  uiError.value = ''
  if (payload?.out) {
    outDir.value = payload.out
  } else if (payload?.root) {
    outDir.value = `${String(payload.root).replace(/[\\/]+$/, '')}/rag_upload`
  }
  startRagExport(payload)
}

watch(result, (value) => {
  if (taskKind.value === 'rag-export' && value?.out) {
    outDir.value = value.out
  }
})

async function onOpen() {
  uiError.value = ''
  try {
    await openFolder(outDir.value)
  } catch (exc) {
    uiError.value = exc.message
  }
}

onMounted(() => {
  let saved = ''
  try {
    saved = localStorage.getItem('wechat-dl-theme') || ''
  } catch {
    /* 忽略 */
  }
  applyTheme(
    saved || (window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'),
  )
  refreshCreds()
})

onBeforeUnmount(() => {
  closeCredentialStream?.()
  closeCredentialStream = null
})
</script>

<template>
  <div class="app-shell">
    <a class="skip-link" href="#main">跳到主要内容</a>
    <header class="app-header">
      <div class="shell-width header-inner">
        <h1 class="brand">
          <svg viewBox="0 0 40 40" aria-hidden="true">
            <defs>
              <linearGradient id="logo" x2="0.9" y2="1">
                <stop stop-color="#1cca88"/><stop offset="1" stop-color="#008967"/>
              </linearGradient>
            </defs>
            <rect width="40" height="40" rx="12" fill="url(#logo)"/>
            <path d="M7 19c0-6.5 5.3-11.5 13-11.5S33 12.5 33 19s-5.3 11.5-13 11.5c-1.7 0-3.4-.3-5-.8L9.6 33l.9-6.1A10.8 10.8 0 0 1 7 19Z" fill="white"/>
            <path d="M20 13v11m-5-5 5 5 5-5" stroke="#05a574" fill="none" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/>
          </svg>
          公众号下载器
        </h1>
        <nav class="workspace-nav" aria-label="工作台">
          <button type="button" class="nav-action current" aria-current="page" @click="composer.focus()">
            <el-icon><Document /></el-icon>文章下载
          </button>
          <button type="button" class="nav-action tools-entry" :disabled="running" @click="download.openTools()">
            <el-icon><Grid /></el-icon>批量工具
          </button>
          <button type="button" class="nav-action" :disabled="running" @click="download.openRagDialog()">
            <el-icon><Box /></el-icon>知识库打包
          </button>
        </nav>
        <div class="header-actions">
          <div class="credential-status" role="status" :class="{ 'is-ready': creds.found && creds.verified, 'is-pending': creds.loading }">
            <span class="status-indicator"></span>
            <span v-if="creds.loading">正在检测凭据</span>
            <span v-else-if="creds.found" :title="[creds.source, creds.uin].filter(Boolean).join(' · ')">
              <span class="credential-origin">{{ creds.manual ? '手动' : '自动' }}</span>凭据{{ creds.verified ? '已验证' : creds.verification_failed ? '验证失败' : '未验证' }}
            </span>
            <span v-else>未检测到凭据</span>
          </div>
          <el-button text :icon="Refresh" :loading="creds.loading" title="验证凭据" aria-label="验证凭据" @click="refreshCreds(true)" />
          <el-button text :icon="Key" title="手动凭据" aria-label="手动凭据" @click="credDialogOpen = true" />
          <span class="divider"></span>
          <el-button text :icon="Setting" title="连接与存储设置" aria-label="连接与存储设置" @click="integrationSettingsOpen = true" />
          <el-button
            text
            :icon="theme === 'dark' ? Sunny : Moon"
            :title="theme === 'dark' ? '切换浅色' : '切换深色'"
            :aria-label="theme === 'dark' ? '切换浅色' : '切换深色'"
            @click="toggleTheme"
          />
        </div>
      </div>
    </header>

    <main id="main" class="shell-width app-main" tabindex="-1">
      <TaskForm
        ref="composer"
        :credentials-ready="creds.found"
        @resolved="source = $event"
        @refresh-creds="refreshCreds(true)"
      />

      <div class="workspace">
        <PreviewPanel
          :source="source"
          :credentials-ready="creds.found"
          :running="running"
          @selection-change="selectedArticles = $event"
          @refresh-creds="refreshCreds(true)"
          @export="download.saveCsv()"
          @focus-source="composer.focus()"
        />

        <DownloadPanel
          ref="download"
          :selected="selectedArticles"
          :source="source"
          :running="running"
          :task-kind="taskKind"
          :finished="finished"
          :error="error || uiError"
          @tool="onTool"
          @submit="onSubmit"
          @sync-db="onSyncDb"
          @rag-export="onRagExport"
          @stop="stop"
          @open="onOpen"
        />
      </div>

      <LogPanel
        :status="status"
        :status-text="statusText"
        :task-kind="taskKind"
        :running="running"
        :logs="logs"
        :stats="stats"
        :elapsed="elapsed"
        :out-dir="outDir"
        @clear="clearLogs"
        @stop="stop"
        @open="onOpen"
      />
    </main>

    <CredentialDialog
      :visible="credDialogOpen"
      @close="credDialogOpen = false"
      @saved="onCredSaved"
    />
    <IntegrationSettingsDialog
      :visible="integrationSettingsOpen"
      :busy="running"
      @close="integrationSettingsOpen = false"
      @resync="onSyncDb"
    />
  </div>
</template>
