<script setup>
import { computed, ref, watch } from 'vue'
import { ArrowLeft, ArrowRight } from '@element-plus/icons-vue'
import { getArticleContent } from '../lib/api'

const props = defineProps({
  active: { type: Object, default: null },
  articles: { type: Array, required: true },
})
const visible = defineModel({ type: Boolean, default: false })
const emit = defineEmits(['navigate'])
const reader = ref(null)
const index = computed(() => props.articles.findIndex((row) => row.url === props.active?.url))
const articleHtml = ref('')
const articleLoading = ref(false)
const articlePreviewError = ref('')

watch(() => props.active?.url, async (url) => {
  if (reader.value) reader.value.scrollTop = 0
  articleHtml.value = ''
  articlePreviewError.value = ''
  if (!url) {
    articleLoading.value = false
    return
  }
  if (props.active.content_html) {
    articleHtml.value = props.active.content_html
    articleLoading.value = false
    return
  }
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
</script>

<template>
  <el-drawer v-model="visible" title="文章预览" size="min(100%, 700px)" class="reader" append-to-body>
    <article v-if="active" ref="reader" class="reader-content">
      <h2>{{ active.title || '未命名文章' }}</h2>
      <div class="preview-meta">
        <span>{{ active.nickname || '微信公众号' }}</span>
        <span v-if="active.publish_time">{{ active.publish_time }}</span>
        <el-link :href="active.url" target="_blank" rel="noopener noreferrer" type="primary">打开原文 ↗</el-link>
      </div>
      <p v-if="active.digest" class="preview-digest">{{ active.digest }}</p>
      <el-skeleton v-if="articleLoading" :rows="7" animated aria-label="正在加载正文" />
      <el-alert v-else-if="articlePreviewError" :title="articlePreviewError" type="error" :closable="false" />
      <div v-else-if="articleHtml" class="article-body-content" v-html="articleHtml"></div>
      <p v-else class="muted">暂无可预览的正文，可打开原文查看。</p>
    </article>
    <template #footer>
      <el-button :icon="ArrowLeft" :disabled="index <= 0" @click="emit('navigate', articles[index - 1])">上一篇</el-button>
      <span>{{ index + 1 }} / {{ articles.length }}</span>
      <el-button :disabled="index < 0 || index >= articles.length - 1" @click="emit('navigate', articles[index + 1])">
        下一篇<el-icon><ArrowRight /></el-icon>
      </el-button>
    </template>
  </el-drawer>
</template>
