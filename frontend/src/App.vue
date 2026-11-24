<script setup>
import { onMounted, ref } from 'vue'
import { Key, Moon, Refresh, Sunny } from '@element-plus/icons-vue'
import CredentialDialog from './components/CredentialDialog.vue'
import LogPanel from './components/LogPanel.vue'
import TaskForm from './components/TaskForm.vue'
import { useTask } from './composables/useTask'
import { getCredentials, openFolder } from './lib/api'

const creds = ref({ loading: true, found: false, manual: false })
const outDir = ref('downloads')
const uiError = ref('')
const theme = ref('light')
const credDialogOpen = ref(false)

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
        <span class="logo"></span>
        <span class="name">微信公众号下载器</span>
        <span class="sub">单篇 · 批量 · 预览</span>
      </div>

      <div class="header-actions">
        <el-tag
          :type="creds.found ? (creds.verified ? 'success' : 'warning') : 'danger'"
          effect="light"
          round
        >
          <template v-if="creds.loading">检测凭据中…</template>
          <template v-else-if="creds.found">
            {{ creds.manual ? '手动凭据' : '凭据候选' }}{{ creds.verified ? '（已验证）' : '（未验证）' }} · {{ creds.uin }}
          </template>
          <template v-else>未检测到凭据</template>
        </el-tag>

        <el-button size="small" :icon="Key" @click="credDialogOpen = true">手动凭据</el-button>
        <el-button size="small" :icon="Refresh" :loading="creds.loading" @click="refreshCreds(true)">
          刷新
        </el-button>
        <el-button
          size="small"
          circle
          :icon="theme === 'dark' ? Sunny : Moon"
          :title="theme === 'dark' ? '切换浅色' : '切换深色'"
          @click="toggleTheme"
        />
      </div>
    </header>

    <main class="app-main">
      <TaskForm
        :running="running"
        :finished="finished"
        :error="error || uiError"
        @submit="onSubmit"
        @stop="stop"
        @open="onOpen"
        @export="onOpen"
        @monitor="onMonitor"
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
  </div>
</template>
