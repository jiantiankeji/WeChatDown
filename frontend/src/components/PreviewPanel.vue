<script setup>
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { RefreshRight } from '@element-plus/icons-vue'
import { previewArticles } from '../lib/api'

const props = defineProps({
  source: { type: Object, default: null },
  credentialsReady: { type: Boolean, default: false },
})
const emit = defineEmits(['selection-change', 'active-change', 'refresh-creds'])
const tableRef = ref(null)
const articles = ref([])
const selected = ref([])
const active = ref(null)
const loading = ref(false)
const error = ref('')
const nextOffset = ref(0)
const canContinue = ref(false)
const tableHeight = ref(400)
let requestSerial = 0

function syncTableHeight() {
  const available = window.innerHeight - 470
  const base = Math.min(600, Math.max(340, available))
  tableHeight.value = window.innerWidth <= 900 ? Math.min(base, 460) : base
}

onMounted(() => {
  syncTableHeight()
  window.addEventListener('resize', syncTableHeight)
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', syncTableHeight)
})

function selectSeed() {
  const seed = props.source
  if (!seed?.url) return
  const normalizedTitle = (value) => String(value || '').replace(/\s+/g, '').trim()
  const seedDate = String(seed.publish_time || '').slice(0, 10)
  const row = articles.value.find((item) => item.url === seed.url) || articles.value.find((item) =>
    item.is_seed && normalizedTitle(item.title) === normalizedTitle(seed.title) &&
    (!seedDate || !item.publish_time || String(item.publish_time).slice(0, 10) === seedDate),
  )
  if (!row) return
  nextTick(() => tableRef.value?.toggleRowSelection(row, true))
  active.value = row
  emit('active-change', row)
}

async function loadMore() {
  if (!props.source?.biz || loading.value || !canContinue.value) return
  const serial = requestSerial
  loading.value = true
  error.value = ''
  try {
    const data = await previewArticles(props.source.biz, nextOffset.value)
    if (serial !== requestSerial) return
    const known = new Set(articles.value.map((item) => item.url))
    for (const article of data.articles || []) {
      const row = { ...article, nickname: props.source.name }
      const found = articles.value.findIndex((item) => item.url === row.url)
      if (found >= 0) articles.value[found] = { ...articles.value[found], ...row }
      else if (!known.has(row.url)) {
        const normalizedTitle = (value) => String(value || '').replace(/\s+/g, '').trim()
        const seedIndex = articles.value.findIndex((item) =>
          item.is_seed && normalizedTitle(item.title) === normalizedTitle(row.title) &&
          (!item.publish_time || !row.publish_time || String(item.publish_time).slice(0, 10) === String(row.publish_time).slice(0, 10)),
        )
        if (seedIndex >= 0) {
          const seed = articles.value[seedIndex]
          const replacement = { ...row, is_seed: true }
          articles.value.splice(seedIndex, 1, replacement)
          selected.value = selected.value.map((item) => item.url === seed.url ? replacement : item)
          if (active.value?.url === seed.url) active.value = replacement
        } else {
          articles.value.push(row)
        }
      }
      known.add(row.url)
    }
    nextOffset.value = data.next_offset ?? 0
    canContinue.value = Boolean(data.can_continue)
    selectSeed()
    emit('selection-change', selected.value)
    emit('active-change', active.value)
  } catch (exc) {
    if (serial === requestSerial) error.value = exc.message || '读取文章列表失败'
  } finally {
    if (serial === requestSerial) loading.value = false
  }
}

function resetForSource(source) {
  requestSerial += 1
  articles.value = []
  selected.value = []
  active.value = null
  nextOffset.value = 0
  canContinue.value = Boolean(source?.biz)
  error.value = ''
  emit('selection-change', [])
  emit('active-change', null)
  if (!source?.biz) return
  if (source.url) {
    const seed = {
      ...source,
      publish_time: source.publish_time || '',
      digest: '',
      is_original: false,
      is_seed: true,
    }
    articles.value.push(seed)
    selected.value = [seed]
    emit('selection-change', selected.value)
    selectSeed()
  }
  loadMore()
}

function onSelectionChange(rows) {
  selected.value = rows
  emit('selection-change', rows)
  if (active.value && !rows.some((item) => item.url === active.value.url)) {
    active.value = rows[0] || null
    emit('active-change', active.value)
  }
}

function setActive(row) {
  active.value = row
  emit('active-change', row)
}

watch(() => props.source?.url, () => resetForSource(props.source), { immediate: true })
</script>

<template>
  <el-card shadow="never" class="preview-panel flow-card article-list-card" :class="{ 'is-empty': !source }">
    <template #header>
      <div class="card-title">
        <div class="list-title-group">
          <span class="step-number">02</span>
          <span class="title-group">
            <span class="title">选择文章</span>
            <span class="title-sub">{{ source ? source.name : '公众号文章列表' }}</span>
          </span>
        </div>
        <span class="preview-total">{{ articles.length }} 篇已载入</span>
      </div>
    </template>

    <div v-if="source" class="article-list-context">
      <span class="context-biz">选择要保存的文章</span>
      <el-button link :icon="RefreshRight" :disabled="loading" @click="resetForSource(source)">重新加载</el-button>
    </div>
    <el-alert v-if="error" type="error" :closable="false" show-icon class="preview-alert">
      <template #title>{{ error }}</template>
      <template #default>
        <div class="source-error-actions">
          <span v-if="!credentialsReady">公众号文章列表需要有效的微信凭据。</span>
          <el-button link type="primary" @click="emit('refresh-creds')">刷新凭据</el-button>
        </div>
      </template>
    </el-alert>

    <div v-if="!source" class="article-empty">
      <span class="empty-index">02</span>
      <strong>等待公众号</strong>
      <span>先在左侧粘贴文章链接并解析</span>
    </div>
    <template v-else>
      <el-table
        ref="tableRef"
        :data="articles"
        row-key="url"
        :height="tableHeight"
        size="small"
        highlight-current-row
        empty-text="正在读取文章…"
        @selection-change="onSelectionChange"
        @row-click="setActive"
      >
        <el-table-column type="selection" width="34" reserve-selection />
        <el-table-column label="文章标题" min-width="150" show-overflow-tooltip>
          <template #default="{ row }">
            <span class="article-title-cell">{{ row.title || '未命名文章' }}</span>
            <el-tag v-if="row.is_seed" size="small" effect="plain" class="seed-tag">输入链接</el-tag>
            <el-tag v-else-if="row.is_original" size="small" type="warning" effect="plain" class="seed-tag">原创</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="日期" width="76" align="right">
          <template #default="{ row }">
            <span class="date-cell">{{ (row.publish_time || '').slice(0, 10) || '—' }}</span>
          </template>
        </el-table-column>
      </el-table>
      <div class="article-list-footer">
        <span>已选 <b>{{ selected.length }}</b> 篇 · 共 {{ articles.length }} 篇</span>
        <el-button size="small" :loading="loading" :disabled="!canContinue" @click="loadMore">
          {{ loading ? '读取中…' : canContinue ? '继续加载' : '已加载全部' }}
        </el-button>
      </div>
    </template>
  </el-card>
</template>
