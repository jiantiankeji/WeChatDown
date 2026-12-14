<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { Box, Download, FolderOpened } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { getArticleContent, getSettings, pickDirectory, saveSettings } from '../lib/api'

const props = defineProps({
  selected: { type: Array, default: () => [] },
  active: { type: Object, default: null },
  running: { type: Boolean, default: false },
  taskKind: { type: String, default: 'download' },
  finished: { type: Boolean, default: false },
  error: { type: String, default: '' },
})
const emit = defineEmits(['submit', 'sync-db', 'rag-export', 'stop', 'open'])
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
const advanced = ref([])
const savingPath = ref(false)
const articleHtml = ref('')
const articleLoading = ref(false)
const articlePreviewError = ref('')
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

watch(() => props.active?.url, async (url) => {
  articleHtml.value = ''
  articlePreviewError.value = ''
  if (!url) return
  articleLoading.value = true
  try {
    const data = await getArticleContent(url)
    if (props.active?.url === url) articleHtml.value = data.content_html || ''
  } catch (exc) {
    if (props.active?.url === url) articlePreviewError.value = exc.message || '正文预览不可用'
  } finally {
    if (props.active?.url === url) articleLoading.value = false
  }
}, { immediate: true })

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

function submit() {
  if (!canDownload.value) return
  emit('submit', {
    links: props.selected.map((item) => item.url).filter(Boolean).join('\n'),
    out: outDir.value || '',
    formats: formats.value,
    delay: delay.value,
    images: images.value,
    media: media.value,
    resume: resume.value,
    sync_db: syncDb.value,
    date_prefix: datePrefix.value,
    proxy: proxy.value || null,
    retries: retries.value,
    single: false,
  })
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
  <el-card shadow="never" class="form-card flow-card preview-card" :class="{ 'is-empty': !active }">
    <template #header>
      <div class="card-title">
        <div class="list-title-group">
          <span class="step-number">03</span>
          <span class="title-group">
            <span class="title">文章预览</span>
            <span class="title-sub">确认正文内容</span>
          </span>
        </div>
      </div>
    </template>

    <template v-if="active">
      <div class="article-preview">
        <div class="preview-eyebrow">文章预览</div>
        <div class="preview-article-title">{{ active.title || '未命名文章' }}</div>
        <div class="preview-meta">
          <span>{{ active.nickname || '微信公众号' }}</span>
          <span v-if="active.publish_time">{{ active.publish_time }}</span>
          <el-link :href="active.url" target="_blank" rel="noopener noreferrer" type="primary">打开原文 ↗</el-link>
        </div>
        <p v-if="active.digest" class="preview-digest">{{ active.digest }}</p>
      </div>
      <div class="article-body-preview">
        <div v-if="articleLoading" class="body-preview-state">正在加载正文预览…</div>
        <div v-else-if="articlePreviewError" class="body-preview-state">{{ articlePreviewError }}</div>
        <div v-else-if="articleHtml" class="article-body-content" v-html="articleHtml"></div>
      </div>
      <div class="selection-summary">
        <span class="selection-count">{{ selected.length }}</span>
        <span>篇已选中</span>
        <span class="selection-hint">当前：{{ active.title || '输入的文章' }}</span>
      </div>
    </template>

    <div v-else class="article-empty preview-waiting">
      <span class="empty-index">03</span>
      <strong>等待选择文章</strong>
      <span>在左侧列表中选中文章后，这里会显示标题与正文预览</span>
    </div>
  </el-card>

  <el-card shadow="never" class="form-card flow-card download-card">
    <template #header>
      <div class="card-title">
        <div class="list-title-group">
          <span class="step-number">04</span>
          <span class="title-group">
            <span class="title">下载配置</span>
            <span class="title-sub">格式与保存位置</span>
          </span>
        </div>
        <span class="preview-total">{{ formats.length }} 种格式</span>
      </div>
    </template>

    <div class="download-settings">
      <div class="setting-label">输出格式</div>
      <div class="format-options">
        <el-checkbox-group v-model="formats">
          <el-checkbox-button value="md">Markdown</el-checkbox-button>
          <el-checkbox-button value="pdf">PDF</el-checkbox-button>
          <el-checkbox-button value="html">HTML</el-checkbox-button>
          <el-checkbox-button value="txt">TXT</el-checkbox-button>
        </el-checkbox-group>
      </div>
      <div class="directory-setting">
        <el-input v-model="outDir" placeholder="保存位置（留空使用默认目录）" clearable />
        <el-button :icon="FolderOpened" title="选择目录" @click="browsePath" />
      </div>
      <div class="path-actions">
        <span>默认：{{ defaultOutDir || '应用默认目录' }}</span>
        <el-button link type="primary" :loading="savingPath" @click="savePath">保存为默认</el-button>
      </div>
      <div class="download-checks">
        <el-checkbox v-model="datePrefix">文件名添加日期</el-checkbox>
        <el-checkbox v-model="images">下载图片</el-checkbox>
        <el-checkbox v-model="media">下载封面与音频</el-checkbox>
        <el-checkbox v-model="resume">断点续传</el-checkbox>
        <el-checkbox v-model="syncDb">同步到数据库</el-checkbox>
      </div>
      <el-collapse v-model="advanced" class="settings advanced-settings">
        <el-collapse-item title="网络高级设置" name="network">
          <el-form-item label="请求间隔（秒）">
            <el-input-number v-model="delay" :min="0" :max="300" :step="0.5" controls-position="right" />
          </el-form-item>
          <el-form-item label="代理地址">
            <el-input v-model="proxy" placeholder="可选，如 http://127.0.0.1:7890" />
          </el-form-item>
          <el-form-item label="失败重试次数">
            <el-input-number v-model="retries" :min="0" :max="10" controls-position="right" />
          </el-form-item>
        </el-collapse-item>
      </el-collapse>
    </div>

    <el-alert v-if="error" :title="error" type="error" show-icon :closable="false" class="flow-alert" />
    <div class="download-actions">
      <template v-if="running">
        <el-button v-if="taskKind === 'sync_db'" type="primary" loading disabled>
          正在同步数据库…
        </el-button>
        <el-button v-else-if="taskKind === 'rag_export'" type="primary" loading disabled>
          正在生成知识库包…
        </el-button>
        <el-button v-else type="danger" plain @click="emit('stop')">停止下载</el-button>
      </template>
      <template v-else>
        <el-button type="primary" :icon="Download" :disabled="!canDownload" @click="submit">
          {{ selected.length ? `下载所选 ${selected.length} 篇` : '先选择文章' }}
        </el-button>
        <el-button
          title="只把本地已下载的文章补录到 MySQL，不会重新下载文章"
          @click="emit('sync-db')"
        >
          仅同步到数据库
        </el-button>
        <el-button
          :icon="Box"
          title="把本地已归档文章整理成可上传知识库的分批 Markdown 包，不会重新下载文章"
          @click="openRagDialog"
        >
          生成知识库包
        </el-button>
      </template>
      <el-button v-if="finished && !running" :icon="FolderOpened" @click="emit('open')">打开目录</el-button>
    </div>
    <p class="download-footnote">单篇与多篇都会按当前配置创建同一种下载任务；“仅同步到数据库”和“生成知识库包”只处理本地已归档内容，不会重新下载文章。</p>
  </el-card>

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
      <p class="rag-export-hint">图片会使用已上传的 OSS 地址；未配置 OSS 时本地图片不会包含在知识库包中。生成过程可在运行日志中查看。</p>
    </div>
    <template #footer>
      <el-button @click="ragDialogOpen = false">取消</el-button>
      <el-button type="primary" :icon="Box" :disabled="running" @click="submitRagExport">开始生成</el-button>
    </template>
  </el-dialog>
</template>
