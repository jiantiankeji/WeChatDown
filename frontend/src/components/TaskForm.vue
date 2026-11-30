<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Close, Download, FolderOpened, Link, Plus, View } from '@element-plus/icons-vue'
import PreviewPanel from './PreviewPanel.vue'
import { ElMessage } from 'element-plus'
import {
  addShortcut,
  classifyLinks,
  deleteShortcut,
  getSettings,
  getShortcuts,
  pickDirectory,
  saveSettings,
} from '../lib/api'

const props = defineProps({
  running: { type: Boolean, default: false },
  finished: { type: Boolean, default: false },
  error: { type: String, default: '' },
})

const emit = defineEmits(['submit', 'stop', 'open', 'export', 'monitor', 'refresh-creds', 'rag-export'])

const links = ref('')
const detected = ref([])
const formats = ref(['md', 'pdf'])
const datePrefix = ref(true)
const images = ref(true)
const media = ref(false)
const originalOnly = ref(false)
const resume = ref(false)
const single = ref(false)
const dryRun = ref(false)
const syncDb = ref(false)
const delay = ref(10)
const keywords = ref('')
const minRead = ref(null)
const timePreset = ref('all')
const since = ref('')
const until = ref('')
const proxy = ref('')
const retries = ref(2)
const bizHint = ref('')
const localError = ref('')
const shortcuts = ref([])
const activePanels = ref(['options'])
const outDir = ref('')
const defaultOutDir = ref('')
const savingPath = ref(false)

let classifyTimer = null

const hasUnknown = computed(() => detected.value.some((item) => item.kind === 'unknown'))
const shownError = computed(() => localError.value || props.error)

// 单篇链接（或勾了“全部按单篇”）时，关键词/阅读量/原创只对批量生效
const singleMode = computed(
  () =>
    single.value ||
    (detected.value.length > 0 && detected.value.every((item) => item.kind === 'article')),
)

const customRange = computed({
  get: () => (since.value && until.value ? [since.value, until.value] : []),
  set: (value) => {
    since.value = value?.[0] || ''
    until.value = value?.[1] || ''
  },
})

function isoDate(date) {
  const offset = date.getTimezoneOffset() * 60000
  return new Date(date.getTime() - offset).toISOString().slice(0, 10)
}

function daysAgo(days) {
  const date = new Date()
  date.setDate(date.getDate() - days)
  return isoDate(date)
}

function applyPreset(preset) {
  if (preset === 'today') {
    since.value = isoDate(new Date())
    until.value = isoDate(new Date())
  } else if (preset === 'month') {
    since.value = daysAgo(30)
    until.value = isoDate(new Date())
  } else if (preset === 'year') {
    since.value = daysAgo(365)
    until.value = isoDate(new Date())
  } else if (preset === 'all') {
    since.value = ''
    until.value = ''
  }
}

function chipType(kind) {
  if (kind === 'article') return 'success'
  if (kind === 'profile') return 'primary'
  return 'warning'
}

function scheduleClassify() {
  clearTimeout(classifyTimer)
  classifyTimer = setTimeout(classify, 350)
}

async function classify() {
  const text = links.value.trim()
  if (!text) {
    detected.value = []
    return
  }
  try {
    const data = await classifyLinks(text)
    detected.value = data.links || []
  } catch {
    /* 识别失败不打断输入 */
  }
}

function getBiz() {
  const item = detected.value.find((entry) => entry.biz)
  if (item) {
    bizHint.value = `__biz=${item.biz}`
    navigator.clipboard?.writeText(item.biz).catch(() => {})
  } else {
    bizHint.value = '未识别到 __biz，请粘贴公众号文章链接'
  }
}

async function loadSettings() {
  try {
    const data = await getSettings()
    outDir.value = data.download_dir || ''
    defaultOutDir.value = data.default_dir || ''
  } catch {
    /* 读取失败时保持默认 */
  }
}

async function browsePath() {
  try {
    const data = await pickDirectory(outDir.value || defaultOutDir.value)
    if (data.path) outDir.value = data.path
  } catch (error) {
    ElMessage.error(error.message || '打开目录选择器失败')
  }
}

async function savePath() {
  savingPath.value = true
  try {
    const data = await saveSettings({ download_dir: outDir.value.trim() })
    outDir.value = data.download_dir || ''
    ElMessage.success('保存路径已更新')
  } catch (error) {
    ElMessage.error(error.message || '保存失败')
  } finally {
    savingPath.value = false
  }
}

async function loadShortcuts() {
  try {
    const data = await getShortcuts()
    shortcuts.value = data.items || []
  } catch {
    shortcuts.value = []
  }
}

function useShortcut(item) {
  const url = item.url
  if (!url) return
  if (links.value.includes(url)) return
  links.value = links.value.trim() ? `${links.value.trim()}\n${url}` : url
}

async function removeShortcut(item) {
  try {
    await deleteShortcut(item.id)
    shortcuts.value = shortcuts.value.filter((entry) => entry.id !== item.id)
  } catch (exc) {
    localError.value = exc.message
  }
}

async function saveCurrentLink() {
  const url = links.value
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean)[0]
  if (!url) {
    localError.value = '请先粘贴链接'
    return
  }
  try {
    const data = await addShortcut({ url })
    const item = data.item
    if (item && !shortcuts.value.some((entry) => entry.id === item.id)) {
      shortcuts.value.push(item)
    }
  } catch (exc) {
    localError.value = exc.message
  }
}

function exportRag() {
  if (props.running) return
  emit('rag-export', { root: outDir.value || '', batch: 50 })
}

function submit() {
  localError.value = ''
  if (!links.value.trim()) {
    localError.value = '请先粘贴链接'
    return
  }
  if (!formats.value.length) {
    localError.value = '请至少选择一种导出格式'
    return
  }
  if (since.value && until.value && since.value > until.value) {
    localError.value = '发布时间区间不合法：起始日期晚于结束日期'
    return
  }

  emit('submit', {
    links: links.value,
    out: outDir.value || '',
    formats: formats.value,
    delay: delay.value,
    images: images.value,
    media: media.value,
    original_only: singleMode.value ? false : originalOnly.value,
    resume: resume.value,
    single: single.value,
    dry_run: dryRun.value,
    sync_db: syncDb.value,
    date_prefix: datePrefix.value,
    start_page: null,
    end_page: null,
    since: since.value || null,
    until: until.value || null,
    keywords: singleMode.value ? null : keywords.value || null,
    min_read: singleMode.value ? null : minRead.value || null,
    proxy: proxy.value || null,
    retries: retries.value,
  })
}

const previewOpen = ref(false)
const previewBiz = ref('')

function openPreview(item) {
  const fallback = shortcuts.value.find((entry) => entry.biz)
  previewBiz.value = item?.biz || fallback?.biz || ''
  previewOpen.value = true
}

function onPreviewDownload(rows) {
  const urls = rows
    .map((item) => item.url)
    .filter(Boolean)
    .join('\n')
  if (!urls) return
  previewOpen.value = false
  emit('submit', {
    links: urls,
    single: true,
    out: 'downloads',
    formats: formats.value,
    delay: delay.value,
    images: images.value,
    media: media.value,
    original_only: false,
    resume: resume.value,
    dry_run: dryRun.value,
    sync_db: syncDb.value,
    date_prefix: datePrefix.value,
    start_page: null,
    end_page: null,
    since: null,
    until: null,
    keywords: null,
    min_read: null,
    proxy: proxy.value || null,
    retries: retries.value,
  })
}

watch(links, scheduleClassify)
onMounted(() => {
  loadShortcuts()
  loadSettings()
})
onBeforeUnmount(() => clearTimeout(classifyTimer))
</script>

<template>
  <el-card shadow="never" class="form-card">
    <template #header>
      <div class="card-title">
        <span class="title">下载</span>
        <el-tag v-if="running" type="warning" effect="light" size="small">进行中</el-tag>
        <el-tag v-else-if="finished" type="success" effect="light" size="small">已完成</el-tag>
      </div>
    </template>

    <el-form label-position="top" @submit.prevent>
      <el-form-item label="微信文章链接">
        <el-input
          v-model="links"
          type="textarea"
          :rows="4"
          resize="none"
          placeholder="粘贴单篇或多篇链接，每行一条；Ctrl/⌘ + Enter 开始"
          @keydown.ctrl.enter.prevent="submit"
          @keydown.meta.enter.prevent="submit"
        />
        <div v-if="detected.length" class="chips">
          <el-tag
            v-for="item in detected"
            :key="item.url"
            :type="chipType(item.kind)"
            size="small"
            effect="plain"
          >
            {{ item.label }}
          </el-tag>
        </div>
        <p v-if="hasUnknown" class="form-tip warn">标记为“无法识别”的链接会在下载时跳过。</p>
        <p v-if="bizHint" class="form-tip">{{ bizHint }}</p>
      </el-form-item>

      <div v-if="shortcuts.length || links.trim()" class="shortcut-row">
        <span class="label">快捷列表</span>
        <span v-for="item in shortcuts" :key="item.id" class="shortcut-item">
          <el-button size="small" @click="useShortcut(item)">{{ item.name }}</el-button>
          <el-button v-if="item.biz" size="small" type="primary" plain @click="openPreview(item)">
            预览
          </el-button>
          <el-button size="small" text :icon="Close" title="移除" @click="removeShortcut(item)" />
        </span>
        <el-button size="small" type="success" plain :icon="Plus" :disabled="!links.trim()" @click="saveCurrentLink">
          收藏
        </el-button>
        <el-button size="small" :disabled="running" @click="$emit('monitor')">检查更新</el-button>
      </div>

      <div class="action-row primary-actions">
        <el-button
          type="primary"
          size="large"
          :icon="Download"
          :loading="running"
          :disabled="!links.trim()"
          @click="submit"
        >
          {{ running ? '下载中…' : '开始下载' }}
        </el-button>
        <el-button size="large" :icon="View" :disabled="running" @click="openPreview()">
          预览文章
        </el-button>
      </div>

      <div class="action-row secondary-actions">
        <el-button :icon="Link" @click="getBiz">获取公众号 id</el-button>
        <el-button :icon="FolderOpened" :disabled="!finished" @click="$emit('open')">打开目录</el-button>
        <el-button :disabled="running" @click="exportRag">生成知识库包</el-button>
        <el-button type="danger" plain :disabled="!running" @click="$emit('stop')">停止</el-button>
      </div>

      <el-collapse v-model="activePanels" class="settings">
        <el-collapse-item title="导出与下载选项" name="options">
          <el-form-item label="保存路径">
            <div class="path-row">
              <el-input v-model="outDir" placeholder="留空使用默认目录；也可填 D:\微信下载" clearable />
              <el-button @click="browsePath">浏览…</el-button>
              <el-button :loading="savingPath" type="primary" plain @click="savePath">保存</el-button>
              <el-button @click="outDir = defaultOutDir">恢复默认</el-button>
            </div>
            <div class="path-hint">默认目录：{{ defaultOutDir || '（未设置）' }}</div>
          </el-form-item>

          <el-form-item label="导出格式">
            <el-checkbox-group v-model="formats">
              <el-checkbox value="html">HTML</el-checkbox>
              <el-checkbox value="pdf">PDF</el-checkbox>
              <el-checkbox value="md">MD</el-checkbox>
              <el-checkbox value="txt">TXT</el-checkbox>
            </el-checkbox-group>
          </el-form-item>

          <el-form-item label="附加选项">
            <div class="check-grid">
              <el-checkbox v-model="datePrefix">文件开头添加日期</el-checkbox>
              <el-checkbox v-model="images">下载图片</el-checkbox>
              <el-checkbox v-model="media">下载封面/音频</el-checkbox>
              <el-checkbox v-if="!singleMode" v-model="originalOnly">只下载原创</el-checkbox>
              <el-checkbox v-model="resume">断点续传</el-checkbox>
              <el-checkbox v-model="single">全部按单篇</el-checkbox>
              <el-checkbox v-model="dryRun">试运行</el-checkbox>
              <el-checkbox v-model="syncDb">同步到数据库</el-checkbox>
            </div>
          </el-form-item>
        </el-collapse-item>

        <el-collapse-item title="筛选与网络" name="filters">
          <el-form-item label="选择时间">
            <el-radio-group v-model="timePreset" @change="applyPreset">
              <el-radio-button value="all">全部</el-radio-button>
              <el-radio-button value="today">当天</el-radio-button>
              <el-radio-button value="month">一个月内</el-radio-button>
              <el-radio-button value="year">一年内</el-radio-button>
              <el-radio-button value="custom">自定义</el-radio-button>
            </el-radio-group>
          </el-form-item>

          <el-form-item v-if="timePreset === 'custom'" label="日期区间">
            <el-date-picker
              v-model="customRange"
              type="daterange"
              value-format="YYYY-MM-DD"
              start-placeholder="起始日期"
              end-placeholder="结束日期"
              style="width: 100%"
            />
          </el-form-item>

          <p v-if="singleMode" class="form-tip">
            当前为单篇下载：关键词筛选、阅读量、原创筛选仅对公众号批量生效。
          </p>

          <el-form-item v-if="!singleMode" label="关键词筛选">
            <el-input v-model="keywords" placeholder="多个关键词用逗号分隔" />
          </el-form-item>

          <el-form-item v-if="!singleMode" label="下载超过阅读量的文章">
            <el-input-number v-model="minRead" :min="0" :step="100" controls-position="right" />
          </el-form-item>

          <el-form-item label="等待时间（秒）">
            <el-input-number v-model="delay" :min="0" :max="300" :step="0.5" controls-position="right" />
          </el-form-item>

          <el-form-item label="网络">
            <div class="net-row">
              <el-input v-model="proxy" placeholder="代理，如 http://127.0.0.1:7890" />
              <el-input-number v-model="retries" :min="0" :max="10" controls-position="right" />
            </div>
          </el-form-item>
        </el-collapse-item>
      </el-collapse>

      <el-alert
        v-if="shownError"
        :title="shownError"
        type="error"
        show-icon
        :closable="false"
        class="form-alert"
      />
    </el-form>

    <PreviewPanel
      :visible="previewOpen"
      :shortcuts="shortcuts"
      :biz="previewBiz"
      :running="running"
      @close="previewOpen = false"
      @download="onPreviewDownload"
      @refresh-creds="$emit('refresh-creds')"
    />
  </el-card>
</template>
