<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { ArrowDown, CopyDocument, Delete, FolderOpened, Tickets } from '@element-plus/icons-vue'

const props = defineProps({
  status: { type: String, default: 'idle' },
  statusText: { type: String, default: '待开始' },
  taskKind: { type: String, default: 'download' },
  running: { type: Boolean, default: false },
  logs: { type: Array, default: () => [] },
  stats: { type: Object, required: true },
  elapsed: { type: Number, default: null },
  outDir: { type: String, default: 'downloads' },
})

const emit = defineEmits(['clear', 'open', 'stop'])

const expanded = ref(false)
const panel = ref(null)
const scrollbarRef = ref(null)
const filter = ref('all')
const copied = ref(false)

const filteredLogs = computed(() => {
  if (filter.value === 'all') return props.logs
  if (filter.value === 'warn') return props.logs.filter((item) => item.level === 'WARNING')
  return props.logs.filter((item) => item.level === 'ERROR')
})

const hasResult = computed(() => !props.running && props.logs.length > 0)

const statusType = computed(() => {
  if (props.status === 'done') return 'success'
  if (props.status === 'failed') return 'danger'
  if (props.status === 'stopped') return 'warning'
  if (props.status === 'running') return 'primary'
  return 'info'
})

function scrollToBottom() {
  nextTick(() => {
    const wrap = scrollbarRef.value?.wrapRef
    if (wrap) wrap.scrollTop = wrap.scrollHeight
  })
}

watch(() => props.running, (running) => {
  if (running) {
    expanded.value = true
    filter.value = 'all'
  }
})
watch(() => props.logs.at(-1), (last) => {
  if (last?.level === 'ERROR') expanded.value = true
  if (expanded.value) scrollToBottom()
})
watch(expanded, (open) => {
  if (!open) return
  scrollToBottom()
  nextTick(() => panel.value?.scrollIntoView({ block: 'nearest' }))
})
watch(filter, scrollToBottom)

async function copyPath() {
  try {
    await navigator.clipboard.writeText(props.outDir)
    copied.value = true
    setTimeout(() => {
      copied.value = false
    }, 1400)
  } catch {
    /* 忽略 */
  }
}
</script>

<template>
  <section ref="panel" class="surface log-card" aria-label="运行日志">
    <button class="log-toggle" :aria-expanded="expanded" aria-controls="log-details" @click="expanded = !expanded">
      <span class="log-title"><el-icon><Tickets /></el-icon>运行日志</span>
      <span class="task-status" :class="statusType" role="status"><i class="status-indicator"></i>{{ statusText }}</span>
      <span v-if="hasResult && elapsed != null" class="log-elapsed">用时 {{ elapsed }} 秒</span>
      <span class="stat-row">
        <span>{{ taskKind === 'rag-export' ? '文章' : '成功' }} <b class="ok">{{ stats.ok }}</b></span>
        <span>{{ taskKind === 'rag-export' ? '批次' : '匹配' }} <b>{{ stats.planned }}</b></span>
        <span>跳过 <b>{{ stats.skipped }}</b></span>
        <span>失败 <b :class="{ failed: stats.failed > 0 }">{{ stats.failed }}</b></span>
      </span>
      <el-icon class="log-arrow"><ArrowDown /></el-icon>
    </button>
    <el-progress v-if="running" :percentage="100" :show-text="false" :indeterminate="true" :stroke-width="3" :duration="3" />
    <div v-show="expanded" id="log-details">
      <div class="log-toolbar">
        <el-radio-group v-model="filter" size="small" aria-label="日志级别">
          <el-radio-button value="all">全部</el-radio-button>
          <el-radio-button value="warn">警告</el-radio-button>
          <el-radio-button value="error">错误</el-radio-button>
        </el-radio-group>
        <span>{{ filteredLogs.length }} 条</span>
        <div class="log-actions">
          <el-button v-if="running" size="small" type="danger" plain @click="emit('stop')">停止任务</el-button>
          <el-button text :icon="CopyDocument" :title="outDir" @click="copyPath">{{ copied ? '已复制' : '复制路径' }}</el-button>
          <el-button text :icon="Delete" :disabled="!logs.length" @click="emit('clear')">清空</el-button>
          <el-button text :icon="FolderOpened" :disabled="!hasResult" @click="emit('open')">打开目录</el-button>
        </div>
      </div>
      <el-scrollbar ref="scrollbarRef" class="log-box">
        <p v-if="!filteredLogs.length" class="log-empty">
          {{ logs.length ? '当前筛选下没有日志' : '任务开始后，进度与错误信息会显示在这里' }}
        </p>
        <div
          v-for="(item, index) in filteredLogs" :key="index"
          class="log-line" :class="String(item.level).toLowerCase()"
        >
          <time>{{ item.time }}</time>
          <span>{{ item.message }}</span>
        </div>
      </el-scrollbar>
    </div>
  </section>
</template>
