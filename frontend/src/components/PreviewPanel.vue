<script setup>
import { computed, ref, watch } from 'vue'
import { RefreshRight } from '@element-plus/icons-vue'
import { exportSelected, previewArticles } from '../lib/api'

const props = defineProps({
  visible: { type: Boolean, default: false },
  shortcuts: { type: Array, default: () => [] },
  biz: { type: String, default: '' },
  running: { type: Boolean, default: false },
})

const emit = defineEmits(['close', 'download', 'refresh-creds'])

const bizValue = ref('')
const articles = ref([])
const selected = ref([])
const loading = ref(false)
const error = ref('')
const nextOffset = ref(0)
const canContinue = ref(true)
const exportPath = ref('')

const bizShortcuts = computed(() => props.shortcuts.filter((item) => item.biz))

async function loadMore() {
  if (!bizValue.value || loading.value) return
  loading.value = true
  error.value = ''
  try {
    const data = await previewArticles(bizValue.value, nextOffset.value)
    const known = new Set(articles.value.map((item) => item.url))
    for (const item of data.articles || []) {
      if (!known.has(item.url)) {
        articles.value.push(item)
        known.add(item.url)
      }
    }
    nextOffset.value = data.next_offset ?? 0
    canContinue.value = Boolean(data.can_continue)
  } catch (exc) {
    error.value = exc.message
  } finally {
    loading.value = false
  }
}

function reload() {
  articles.value = []
  selected.value = []
  nextOffset.value = 0
  canContinue.value = true
  error.value = ''
  exportPath.value = ''
  loadMore()
}

function onSelectionChange(rows) {
  selected.value = rows
}

async function exportList() {
  error.value = ''
  exportPath.value = ''
  try {
    const result = await exportSelected(selected.value, '选中文章')
    exportPath.value = `${result.path}（${result.count} 篇）`
  } catch (exc) {
    error.value = exc.message
  }
}

function download() {
  emit('download', selected.value)
}

watch(
  () => props.visible,
  (open) => {
    if (!open) return
    if (props.biz) bizValue.value = props.biz
    if (bizValue.value && !articles.value.length) loadMore()
  },
)

watch(
  () => props.biz,
  (value) => {
    if (!value || value === bizValue.value) return
    bizValue.value = value
    if (props.visible) reload()
  },
)
</script>

<template>
  <el-dialog
    :model-value="visible"
    title="预览文章"
    width="860px"
    top="6vh"
    append-to-body
    @update:model-value="(value) => { if (!value) emit('close') }"
  >
    <div class="preview-toolbar">
      <el-select v-model="bizValue" placeholder="选择公众号" class="preview-select" @change="reload">
        <el-option
          v-for="item in bizShortcuts"
          :key="item.id"
          :label="item.name"
          :value="item.biz"
        />
      </el-select>
      <el-button
        :loading="loading"
        :disabled="!bizValue || !canContinue"
        @click="loadMore"
      >
        {{ loading ? '加载中…' : canContinue ? '加载更多' : '没有更多了' }}
      </el-button>
    </div>

    <el-alert v-if="error" type="error" :closable="false" show-icon class="preview-alert">
      <template #title>
        <span>{{ error }}</span>
        <el-button link type="primary" size="small" :icon="RefreshRight" @click="emit('refresh-creds')">
          刷新凭据
        </el-button>
      </template>
    </el-alert>

    <el-alert v-if="exportPath" type="success" :closable="false" show-icon class="preview-alert">
      <template #title>已导出：{{ exportPath }}</template>
    </el-alert>

    <el-table
      :data="articles"
      row-key="url"
      height="420"
      size="small"
      empty-text="选择公众号后自动加载第一页；点“加载更多”继续拉取"
      @selection-change="onSelectionChange"
    >
      <el-table-column type="selection" width="46" reserve-selection />
      <el-table-column prop="title" label="标题" min-width="320" show-overflow-tooltip />
      <el-table-column label="发布时间" width="120">
        <template #default="{ row }">{{ (row.publish_time || '').slice(0, 10) }}</template>
      </el-table-column>
      <el-table-column label="原创" width="80" align="center">
        <template #default="{ row }">
          <el-tag v-if="row.is_original" size="small" type="warning" effect="plain">原创</el-tag>
        </template>
      </el-table-column>
    </el-table>

    <template #footer>
      <div class="preview-foot">
        <span class="preview-count">已选 {{ selected.length }} 篇</span>
        <el-button :disabled="!selected.length" @click="exportList">导出清单</el-button>
        <el-button
          type="primary"
          :disabled="!selected.length || running"
          @click="download"
        >
          下载所选
        </el-button>
      </div>
    </template>
  </el-dialog>
</template>
