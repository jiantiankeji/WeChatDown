<script setup>
import { computed, onMounted, ref } from 'vue'
import { ArrowRight, Box, Check, Download, Folder, FolderOpened, Operation, Setting } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { getSettings, pickDirectory, saveSettings, exportSelected } from '../lib/api'
import ToolsDialog from './ToolsDialog.vue'

const props = defineProps({
  source: Object,
  selected: { type: Array, default: () => [] },
  running: { type: Boolean, default: false },
  taskKind: { type: String, default: 'download' },
  finished: { type: Boolean, default: false },
  error: { type: String, default: '' },
})
const emit = defineEmits(['submit', 'sync-db', 'rag-export', 'stop', 'open', 'tool'])
const toolsOpen = ref(false)
const minRead = ref(0)
const layout = ref('rag')
const timeout = ref(30)
const pageDelay = ref(5)
const formats = ref(['md', 'pdf'])
const outDir = ref('')
const defaultOutDir = ref('')
const ragDialogOpen = ref(false)
const ragBatch = ref(50)
const ragLimit = ref(0)
const ragOutDir = ref('')
const datePrefix = ref(true)
const images = ref(true)
const media = ref(false)
const resume = ref(false)
const syncDb = ref(false)
const delay = ref(3)
const proxy = ref('')
const retries = ref(2)
const advanced = ref(false)
const choices = [
  { value: 'md', label: 'Markdown' },
  { value: 'pdf', label: 'PDF' },
  { value: 'html', label: 'HTML' },
  { value: 'txt', label: 'TXT' },
]
const savingPath = ref(false)
const canDownload = computed(() => props.selected.length > 0 && !props.running && formats.value.length > 0)
const ragRoot = computed(() => (outDir.value || defaultOutDir.value || '').trim())
const ragDefaultOut = computed(() =>
  ragRoot.value ? `${ragRoot.value.replace(/[\\/]+$/, '')}/rag_upload` : '归档目录/rag_upload',
)

onMounted(async () => {
  try {
    const settings = await getSettings()
    outDir.value = settings.download_dir || ''
    defaultOutDir.value = settings.default_dir || ''
  } catch { /* 使用应用默认值 */ }
})

function openTools() {
  if (!props.running) toolsOpen.value = true
}

defineExpose({ saveCsv, openTools, openRagDialog })

async function browsePath() {
  try {
    const result = await pickDirectory(outDir.value || defaultOutDir.value)
    if (result.path) outDir.value = result.path
  } catch (exc) {
    ElMessage.error(exc.message || '打开目录选择器失败')
  }
}

async function savePath() {
  savingPath.value = true
  try {
    const result = await saveSettings({ download_dir: outDir.value.trim() })
    outDir.value = result.download_dir || ''
    ElMessage.success('保存路径已更新')
  } catch (exc) {
    ElMessage.error(exc.message || '保存失败')
  } finally {
    savingPath.value = false
  }
}

const options = computed(() => ({
  out: ragRoot.value,
  min_read: minRead.value > 0 ? minRead.value : null,
  layout: layout.value,
  timeout: timeout.value,
  page_delay: pageDelay.value,
  formats: formats.value,
  delay: delay.value,
  images: images.value,
  media: media.value,
  resume: resume.value,
  sync_db: syncDb.value,
  date_prefix: datePrefix.value,
  proxy: proxy.value || null,
  retries: retries.value,
}))

function selection() {
  return props.selected.map(({ content_html, articles, ...item }) => item)
}

function submit() {
  if (!canDownload.value) return
  emit('submit', {
    ...options.value,
    links: props.selected.map((item) => item.url).filter(Boolean).join('\n'),
    articles: selection(),
  })
}

async function saveCsv() {
  try {
    const result = await exportSelected(selection(), ragRoot.value)
    ElMessage.success('清单已保存到 ' + result.path)
  } catch (error) {
    ElMessage.error(error.message)
  }
}

function openRagDialog() {
  if (props.running) return
  ragDialogOpen.value = true
}

async function browseRagOutDir() {
  try {
    const result = await pickDirectory(ragOutDir.value || ragRoot.value || '')
    if (result.path) ragOutDir.value = result.path
  } catch (exc) {
    ElMessage.error(exc.message || '打开目录选择器失败')
  }
}

function submitRagExport() {
  if (props.running) return
  emit('rag-export', {
    root: ragRoot.value,
    out: ragOutDir.value.trim(),
    batch: ragBatch.value || 50,
    limit: Number(ragLimit.value) > 0 ? Number(ragLimit.value) : null,
  })
  ragDialogOpen.value = false
}
</script>

<template>
  <section class="surface download-card" aria-labelledby="download-heading">
    <div class="panel-header">
      <h2 id="download-heading"><el-icon><Operation /></el-icon>下载设置</h2>
      <el-button v-if="finished && !running" text :icon="FolderOpened" @click="emit('open')">打开目录</el-button>
    </div>

    <div class="download-settings">
      <div>
        <div class="setting-label">输出格式<span>可多选</span></div>
        <el-checkbox-group v-model="formats" aria-label="输出格式" class="format-options">
          <el-checkbox v-for="format in choices" :key="format.value" :value="format.value">
            {{ format.label }}<el-icon v-if="formats.includes(format.value)"><Check /></el-icon>
          </el-checkbox>
        </el-checkbox-group>
        <p v-if="!formats.length" class="format-error" role="alert">请至少选择一种输出格式</p>
      </div>

      <div>
        <div class="setting-label">
          <label for="output-path">保存位置</label>
          <el-button link type="primary" :loading="savingPath" @click="savePath">保存为默认</el-button>
        </div>
        <div class="directory-setting">
          <el-input
            id="output-path" v-model="outDir" :prefix-icon="Folder"
            :placeholder="defaultOutDir || '使用应用默认目录'" :title="outDir || defaultOutDir" clearable
          />
          <el-button :icon="FolderOpened" title="选择目录" aria-label="选择目录" @click="browsePath" />
        </div>
        <p v-if="outDir && defaultOutDir && outDir !== defaultOutDir" class="path-hint" :title="defaultOutDir">默认目录 {{ defaultOutDir }}</p>
      </div>

      <div>
        <div class="setting-label">下载选项</div>
        <div class="download-checks">
          <el-checkbox v-model="datePrefix">文件名添加日期</el-checkbox>
          <el-checkbox v-model="images">下载图片</el-checkbox>
          <el-checkbox v-model="media">下载封面与音频</el-checkbox>
          <el-checkbox v-model="resume">断点续传</el-checkbox>
          <el-checkbox v-model="syncDb">同步到数据库</el-checkbox>
          <el-popconfirm title="将保存目录中的归档同步到 MySQL？" width="248" confirm-button-text="同步" cancel-button-text="取消" @confirm="emit('sync-db', ragRoot)">
            <template #reference>
              <el-button link type="primary" :disabled="running" title="补录本地归档，无需重新下载">仅同步本地归档</el-button>
            </template>
          </el-popconfirm>
        </div>
      </div>
    </div>

    <button class="advanced-entry" type="button" @click="advanced = true">
      <el-icon><Setting /></el-icon>高级设置<span>阅读量、目录与网络</span><el-icon><ArrowRight /></el-icon>
    </button>
    <el-alert v-if="error" :title="error" type="error" show-icon :closable="false" />
    <div class="download-actions">
      <el-button v-if="running" type="danger" plain @click="emit('stop')">停止{{ taskKind === 'monitor' ? '监测' : '任务' }}</el-button>
      <el-button v-else type="primary" :icon="Download" :disabled="!canDownload" @click="submit">
        {{ selected.length ? '下载所选 ' + selected.length + ' 篇' : '开始下载' }}
      </el-button>
    </div>
  </section>

  <el-dialog v-model="advanced" title="高级设置" width="490px" append-to-body>
    <el-form class="advanced-settings" label-position="left" label-width="auto">
      <el-form-item label="最低阅读量（0 不限制）">
        <el-input-number v-model="minRead" :min="0" :precision="0" controls-position="right" />
      </el-form-item>
      <p v-if="minRead" class="flow-hint">需要有效凭据。微信未返回阅读量的文章将跳过。</p>
      <el-form-item label="归档方式">
        <el-select v-model="layout">
          <el-option value="rag" label="按年份和月份" />
          <el-option value="classic" label="按公众号" />
        </el-select>
      </el-form-item>
      <el-form-item label="历史翻页间隔（秒）">
        <el-input-number v-model="pageDelay" :min="0" :max="300" controls-position="right" />
      </el-form-item>
      <el-form-item label="请求超时（秒）">
        <el-input-number v-model="timeout" :min="1" :max="300" controls-position="right" />
      </el-form-item>
      <el-form-item label="请求间隔（秒）">
        <el-input-number v-model="delay" :min="0" :max="300" :step="0.5" controls-position="right" />
      </el-form-item>
      <el-form-item label="代理地址">
        <el-input v-model="proxy" placeholder="可选，如 http://127.0.0.1:7890" />
      </el-form-item>
      <el-form-item label="失败重试次数">
        <el-input-number v-model="retries" :min="0" :max="10" controls-position="right" />
      </el-form-item>
    </el-form>
    <template #footer>
      <el-button type="primary" @click="advanced = false">完成</el-button>
    </template>
  </el-dialog>

  <ToolsDialog v-model="toolsOpen" :source="source" :defaults="options" @start="(kind, payload) => emit('tool', kind, payload)" />

  <el-dialog
    v-model="ragDialogOpen"
    title="生成知识库包"
    width="560px"
    append-to-body
    :close-on-click-modal="false"
  >
    <div class="rag-export-dialog">
      <p class="integration-intro">
        把本地已归档文章按类目整理成可上传百炼等知识库的分批 Markdown 包，并生成分类清单与 README。只读取本地归档，不请求微信接口，也不会重新下载文章。
      </p>
      <el-form label-position="top" class="integration-form">
        <el-form-item label="来源归档目录">
          <el-input :model-value="ragRoot" readonly placeholder="使用应用默认归档目录" />
        </el-form-item>
        <div class="integration-grid">
          <el-form-item label="每批文章数">
            <el-input-number v-model="ragBatch" :min="1" :max="200" controls-position="right" />
          </el-form-item>
          <el-form-item label="最多处理篇数（0 为全部）">
            <el-input-number v-model="ragLimit" :min="0" :max="100000" controls-position="right" />
          </el-form-item>
        </div>
        <el-form-item label="输出目录（可选）">
          <div class="rag-out-row">
            <el-input v-model="ragOutDir" :placeholder="`留空输出到：${ragDefaultOut}`" clearable />
            <el-button :icon="FolderOpened" title="选择输出目录" @click="browseRagOutDir" />
          </div>
        </el-form-item>
      </el-form>
      <p class="rag-export-hint">已配置 OSS 时会将本地图片上传到对应的 Bucket。未配置时仅保留可用的远程图片地址。生成过程可在运行日志中查看。</p>
    </div>
    <template #footer>
      <el-button @click="ragDialogOpen = false">取消</el-button>
      <el-button type="primary" :icon="Box" :disabled="running" @click="submitRagExport">开始生成</el-button>
    </template>
  </el-dialog>
</template>
