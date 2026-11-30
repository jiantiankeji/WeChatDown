<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { Download, FolderOpened } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { getArticleContent, getSettings, pickDirectory, saveSettings } from '../lib/api'

const props = defineProps({
  selected: { type: Array, default: () => [] },
  active: { type: Object, default: null },
  running: { type: Boolean, default: false },
  finished: { type: Boolean, default: false },
  error: { type: String, default: '' },
})
const emit = defineEmits(['submit', 'stop', 'open'])
const formats = ref(['md', 'pdf'])
const outDir = ref('')
const defaultOutDir = ref('')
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
      <el-button v-if="running" type="danger" plain @click="emit('stop')">停止下载</el-button>
      <el-button v-else type="primary" :icon="Download" :disabled="!canDownload" @click="submit">
        {{ selected.length ? `下载所选 ${selected.length} 篇` : '先选择文章' }}
      </el-button>
      <el-button v-if="finished" :icon="FolderOpened" @click="emit('open')">打开目录</el-button>
    </div>
    <p class="download-footnote">单篇与多篇都会按当前配置创建同一种下载任务。</p>
  </el-card>
</template>
