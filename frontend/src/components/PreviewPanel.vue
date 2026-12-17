<script setup>
import { nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { ArrowDown, DocumentCopy, Filter, List, RefreshRight, View } from '@element-plus/icons-vue'
import ArticleReader from './ArticleReader.vue'
import EmptyArchive from './EmptyArchive.vue'
import { previewArticles } from '../lib/api'

const props = defineProps({
  source: { type: Object, default: null },
  running: Boolean,
  credentialsReady: { type: Boolean, default: false },
})
const emit = defineEmits(['selection-change', 'export', 'focus-source', 'refresh-creds'])
const tableRef = ref(null)
const articles = ref([])
const selected = ref([])
const active = ref(null)
const loading = ref(false)
const error = ref('')
const nextOffset = ref(0)
const canContinue = ref(false)
const filtersOpen = ref(false)
const reading = ref(false)
const keyword = ref('')
const range = ref(null)
const original = ref(false)
let requestSerial = 0

const narrowScreen = window.matchMedia('(max-width: 560px)')
const stackedDate = ref(narrowScreen.matches)
function updateColumns(event) {
  stackedDate.value = event.matches
}
narrowScreen.addEventListener('change', updateColumns)
onBeforeUnmount(() => narrowScreen.removeEventListener('change', updateColumns))

function selectMatching() {
  const query = keyword.value.trim().toLowerCase()
  const matches = articles.value.filter((row) => {
    const day = (row.publish_time || '').slice(0, 10)
    return (!query || (row.title || '').toLowerCase().includes(query))
      && (!range.value || (day >= range.value[0] && day <= range.value[1]))
      && (!original.value || row.is_original)
  })
  tableRef.value?.clearSelection()
  matches.forEach((row) => tableRef.value?.toggleRowSelection(row, true))
  setActive(matches[0] || null)
}

function preview(row, column) {
  if (column?.type === 'selection') return
  setActive(row)
  reading.value = true
}

function clearFilters() {
  keyword.value = ''
  range.value = null
  original.value = false
}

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
      if (found >= 0) Object.assign(articles.value[found], row)
      else if (!known.has(row.url)) {
        const normalizedTitle = (value) => String(value || '').replace(/\s+/g, '').trim()
        const seedIndex = articles.value.findIndex((item) =>
          item.is_seed && normalizedTitle(item.title) === normalizedTitle(row.title) &&
          (!item.publish_time || !row.publish_time || String(item.publish_time).slice(0, 10) === String(row.publish_time).slice(0, 10)),
        )
        if (seedIndex >= 0) {
          const seed = articles.value[seedIndex]
          // Keep the row identity and checkbox state when the history URL differs from the pasted link.
          Object.assign(seed, row, { url: seed.url, full_link: row.url })
        } else {
          articles.value.push(row)
        }
      }
      known.add(row.url)
    }
    nextOffset.value = data.next_offset ?? 0
    canContinue.value = Boolean(data.can_continue)
    if (!active.value && !selected.value.length && !props.source.url && articles.value.length) {
      setActive(articles.value[0])
    }
    emit('selection-change', selected.value)
  } catch (exc) {
    if (serial === requestSerial) error.value = exc.message || '读取文章列表失败'
  } finally {
    if (serial === requestSerial) loading.value = false
  }
}

function resetForSource(source) {
  requestSerial += 1
  tableRef.value?.clearSelection()
  clearFilters()
  filtersOpen.value = false
  reading.value = false
  tableRef.value?.setScrollTop(0)
  loading.value = false
  articles.value = []
  selected.value = []
  active.value = null
  nextOffset.value = 0
  canContinue.value = Boolean(source?.biz)
  error.value = ''
  emit('selection-change', [])

  if (!source) return
  if (source.articles?.length) {
    articles.value = source.articles
    nextTick(selectMatching)
    return
  }
  if (source.url) {
    const seed = {
      ...source,
      publish_time: source.publish_time || '',
      digest: source.digest || '',
      is_original: Boolean(source.is_original),
      is_seed: true,
    }
    articles.value.push(seed)
    selected.value = [seed]
    emit('selection-change', selected.value)
    selectSeed()
  }
  if (source.biz && props.credentialsReady) loadMore()
}

function onSelectionChange(rows) {
  selected.value = rows
  emit('selection-change', rows)
  if (active.value && !rows.some((item) => item.url === active.value.url)) {
    active.value = rows[0] || null
  }
}

function setActive(row) {
  active.value = row
}

watch(() => props.source, resetForSource, { immediate: true })
watch(() => props.credentialsReady, (ready) => {
  if (ready && canContinue.value && nextOffset.value === 0) loadMore()
})
</script>

<template>
  <section class="surface article-list" aria-labelledby="list-title">
    <div class="panel-header">
      <h2 id="list-title"><el-icon><List /></el-icon>文章列表<span class="count">{{ articles.length }}</span></h2>
      <div class="panel-buttons">
        <el-button v-if="source" text :icon="RefreshRight" aria-label="重新加载" title="重新加载" :disabled="loading" @click="resetForSource(source)" />
        <el-button
          text :icon="Filter" aria-label="筛选勾选" title="筛选勾选" :disabled="!articles.length" :class="{ 'is-active': filtersOpen }"
          :aria-expanded="filtersOpen" @click="filtersOpen = !filtersOpen"
        >筛选勾选</el-button>
        <el-button text :icon="DocumentCopy" aria-label="导出清单" :disabled="!selected.length || running" title="将所选文章导出为 CSV" @click="emit('export')">导出清单</el-button>
      </div>
    </div>
    <p v-if="source?.biz && !credentialsReady && !error" class="list-notice">
      {{ source.url ? '当前文章可直接下载。' : '' }}读取历史文章需要有效凭据。
    </p>
    <div v-if="filtersOpen" class="article-filters">
      <el-input v-model="keyword" clearable placeholder="标题关键词" aria-label="标题关键词" @keyup.enter="selectMatching" />
      <el-date-picker v-model="range" type="daterange" value-format="YYYY-MM-DD" start-placeholder="开始日期" end-placeholder="结束日期" />
      <el-checkbox v-model="original">仅原创</el-checkbox>
      <el-button text @click="clearFilters">重置条件</el-button>
      <el-button type="primary" plain @click="selectMatching">勾选匹配文章</el-button>
    </div>
    <el-alert v-if="error" type="error" :closable="false" show-icon>
      <template #title>{{ error }}</template>
      <template #default>
        <span v-if="!credentialsReady">公众号文章列表需要有效的微信凭据。</span>
        <el-button link type="primary" @click="emit('refresh-creds')">刷新凭据</el-button>
      </template>
    </el-alert>
    <div class="table-area">
      <el-table
        ref="tableRef" :data="articles" row-key="url" height="100%"
        :row-class-name="({ row }) => row.url === active?.url ? 'current-row' : ''"
        @selection-change="onSelectionChange" @row-click="preview"
      >
        <el-table-column type="selection" width="48" align="center" reserve-selection />
        <el-table-column label="文章标题" min-width="118">
          <template #default="{ row }">
            <div class="article-cell" :title="row.title">
              <span class="row-title">{{ row.title || '未命名文章' }}</span>
              <el-tag v-if="row.is_seed" size="small" effect="light">输入链接</el-tag>
              <el-tag v-else-if="row.is_original" size="small" type="success" effect="light">原创</el-tag>
              <span v-if="stackedDate && row.publish_time" class="date-cell">{{ row.publish_time.slice(0, 10) }}</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column v-if="!stackedDate" label="发布日期" align="center" width="114">
          <template #default="{ row }">
            <span class="date-cell">{{ (row.publish_time || '').slice(0, 10) || '—' }}</span>
          </template>
        </el-table-column>
        <el-table-column label="预览" align="center" width="64">
          <template #default="{ row }">
            <el-button text :icon="View" title="预览正文" :aria-label="'预览 ' + row.title" @click.stop="preview(row)" />
          </template>
        </el-table-column>
        <template #empty>
          <el-skeleton v-if="loading" :rows="4" animated />
          <div v-else class="archive-empty">
            <EmptyArchive />
            <strong>{{ source ? '暂时没有可显示的文章' : '还没有文章' }}</strong>
            <span v-if="source">{{ error ? '请检查上方提示后重新加载' : '可尝试重新加载或解析其他链接' }}</span>
            <span v-else>在上方<button @click="emit('focus-source')">粘贴文章链接</button>并解析，文章将显示在这里</span>
          </div>
        </template>
      </el-table>
    </div>
    <footer class="list-footer">
      <span>已选 <b>{{ selected.length }}</b> 篇<span class="total">共 {{ articles.length }} 篇</span></span>
      <el-button v-if="selected.length" text @click="tableRef.clearSelection()">取消选择</el-button>
      <el-button v-if="canContinue || loading" text type="primary" :icon="ArrowDown" :loading="loading" @click="loadMore">
        {{ loading ? '读取中' : '继续加载' }}
      </el-button>
      <span v-else-if="articles.length">已加载全部</span>
    </footer>
    <ArticleReader v-model="reading" :active="active" :articles="articles" @navigate="setActive" />
  </section>
</template>
