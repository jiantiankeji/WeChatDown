<script setup>
import { onMounted, ref } from 'vue'
import { Key, Moon, Refresh, Setting, Sunny } from '@element-plus/icons-vue'
import CredentialDialog from './components/CredentialDialog.vue'
import IntegrationSettingsDialog from './components/IntegrationSettingsDialog.vue'
import LogPanel from './components/LogPanel.vue'
import TaskForm from './components/TaskForm.vue'
import { useTask } from './composables/useTask'
import { getCredentials, openFolder } from './lib/api'

const creds = ref({ loading: true, found: false, manual: false })
const outDir = ref('downloads')
const uiError = ref('')
const theme = ref('light')
const credDialogOpen = ref(false)
const integrationSettingsOpen = ref(false)

const {
  status,
  statusText,
  running,
  finished,
  elapsed,
  stats,
  logs,
  error,
  start,
  startMonitor,
  startRagExport,
  stop,
  clearLogs,
} = useTask()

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
  creds.value = { ...creds.value, loading: true }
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

function onRagExport(payload) {
  uiError.value = ''
  startRagExport(payload)
}

function onMonitor() {
  uiError.value = ''
  startMonitor({ dry_run: false })
}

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
</script>

<template>
  <div class="app-shell">
    <header class="app-header">
      <div class="app-brand">
        <span class="logo" aria-hidden="true"><span></span></span>
        <div class="brand-copy">
          <span class="name">微信公众号下载器</span>
          <span class="sub">单篇 · 批量 · 预览</span>
        </div>
      </div>

      <div class="header-actions">
        <div class="credential-status" :class="{ 'is-ready': creds.found && creds.verified, 'is-pending': creds.loading }">
          <span class="status-indicator"></span>
          <span v-if="creds.loading">正在检测凭据</span>
          <span v-else-if="creds.found">
            {{ creds.manual ? '手动凭据' : '凭据候选' }}{{ creds.verified ? ' · 已验证' : ' · 未验证' }}<span v-if="creds.uin" class="credential-uin">{{ creds.uin }}</span>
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

    <main class="app-main">
      <section class="page-intro">
        <div>
          <p class="page-kicker">文章采集与归档</p>
          <h1>单篇、批量与预览，一处完成。</h1>
          <p class="page-description">粘贴公众号文章或主页链接，配置导出选项并查看任务进度。</p>
        </div>
        <div class="intro-note">
          <span class="intro-note-label">支持方式</span>
          <span>单篇文章 <i></i> 公众号批量 <i></i> 文章预览</span>
        </div>
      </section>

      <TaskForm
        :running="running"
        :finished="finished"
        :error="error || uiError"
        @submit="onSubmit"
        @stop="stop"
        @open="onOpen"
        @export="onOpen"
        @monitor="onMonitor"
        @rag-export="onRagExport"
        @refresh-creds="refreshCreds(true)"
      />

      <LogPanel
        :status="status"
        :status-text="statusText"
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
      @close="integrationSettingsOpen = false"
    />
  </div>
</template>
