<script setup>
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Key, Moon, Refresh, Setting, Sunny } from '@element-plus/icons-vue'
import CredentialDialog from './components/CredentialDialog.vue'
import DownloadPanel from './components/DownloadPanel.vue'
import IntegrationSettingsDialog from './components/IntegrationSettingsDialog.vue'
import LogPanel from './components/LogPanel.vue'
import PreviewPanel from './components/PreviewPanel.vue'
import TaskForm from './components/TaskForm.vue'
import { useTask } from './composables/useTask'
import { getCredentials, openFolder, startCredentialRefresh, streamTask } from './lib/api'

const creds = ref({ loading: true, found: false, manual: false })
const outDir = ref('downloads')
const uiError = ref('')
const theme = ref('light')
const credDialogOpen = ref(false)
const integrationSettingsOpen = ref(false)
const source = ref(null)
const selectedArticles = ref([])
const activeArticle = ref(null)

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
      const task = await startCredentialRefresh(source.value?.biz || '')
      closeCredentialStream = streamTask(task.task_id, {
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

function onSyncDb() {
  uiError.value = ''
  integrationSettingsOpen.value = false
  startSyncDb({})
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
  if (taskKind.value === 'rag_export' && value?.out) {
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
      <div class="app-brand">
        <span class="logo" aria-hidden="true"><span></span></span>
        <div class="brand-copy">
          <span class="name">微信公众号下载器</span>
          <span class="sub">公众号文章归档工作台</span>
        </div>
      </div>

      <div class="header-actions">
        <div class="credential-status" :class="{ 'is-ready': creds.found && creds.verified, 'is-pending': creds.loading }">
          <span class="status-indicator"></span>
          <span v-if="creds.loading">正在检测凭据</span>
          <span v-else-if="creds.found">
            {{ creds.manual ? '手动凭据' : '凭据候选' }}{{ creds.verified ? ' · 已验证' : creds.verification_failed ? ' · 验证未通过' : ' · 未验证' }}<span v-if="creds.uin" class="credential-uin">{{ creds.uin }}</span>
          </span>
          <span v-else>未检测到凭据</span>
        </div>

        <el-button class="utility-button" size="default" :icon="Setting" @click="integrationSettingsOpen = true">连接设置</el-button>
        <el-button class="utility-button" size="default" :icon="Key" @click="credDialogOpen = true">手动凭据</el-button>
        <el-button class="utility-button" size="default" :icon="Refresh" :loading="creds.loading" @click="refreshCreds(true)">
          刷新
        </el-button>
        <el-button
          class="theme-button"
          size="small"
          circle
          :icon="theme === 'dark' ? Sunny : Moon"
          :title="theme === 'dark' ? '切换浅色' : '切换深色'"
          @click="toggleTheme"
        />
      </div>
    </header>

    <main id="main" class="app-main" tabindex="-1">
      <section class="page-intro">
        <div class="intro-copy">
          <p class="page-kicker">文章采集与归档</p>
          <h1>识别公众号，挑选文章，批量归档。</h1>
          <p class="page-description">粘贴任意一篇公众号文章链接，浏览该号的文章列表，选好内容与下载配置后统一开始。</p>
        </div>
        <ol class="intro-steps" aria-label="工作流程">
          <li><b>01</b>解析来源</li>
          <li><b>02</b>自选文章</li>
          <li><b>03</b>阅读正文</li>
          <li><b>04</b>下载配置</li>
        </ol>
      </section>

      <TaskForm
        :credentials-ready="creds.found && creds.verified"
        @resolved="source = $event"
        @refresh-creds="refreshCreds(true)"
      />

      <PreviewPanel
        :source="source"
        :credentials-ready="creds.found && creds.verified"
        @selection-change="selectedArticles = $event"
        @active-change="activeArticle = $event"
        @refresh-creds="refreshCreds(true)"
      />

      <DownloadPanel
        :selected="selectedArticles"
        :active="activeArticle"
        :running="running"
        :task-kind="taskKind"
        :finished="finished"
        :error="error || uiError"
        @submit="onSubmit"
        @sync-db="onSyncDb"
        @rag-export="onRagExport"
        @stop="stop"
        @open="onOpen"
      />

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
