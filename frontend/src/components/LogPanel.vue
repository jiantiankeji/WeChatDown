<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { Tickets } from '@element-plus/icons-vue'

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

const emit = defineEmits(['clear', 'open'])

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

watch(() => props.logs.length, scrollToBottom)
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
  <el-card shadow="never" class="log-card">
    <template #header>
      <div class="card-title">
        <span class="title-group">
          <span class="title">运行日志</span>
          <span class="title-sub">实时进度与错误</span>
        </span>
        <div class="log-head-right">
          <el-tag :type="statusType" effect="light" size="small">{{ statusText }}</el-tag>
          <span v-if="hasResult && elapsed != null" class="log-elapsed">用时 {{ elapsed }} 秒</span>
        </div>
      </div>
    </template>

    <div class="stat-row">
      <template v-if="taskKind === 'rag_export'">
        <span class="ok"><small>文章</small><b>{{ stats.ok }}</b></span>
        <span><small>批次</small><b>{{ stats.planned }}</b></span>
        <span><small>跳过</small><b>{{ stats.skipped }}</b></span>
        <span :class="{ failed: stats.failed > 0 }"><small>失败</small><b>{{ stats.failed }}</b></span>
      </template>
      <template v-else>
        <span class="ok"><small>成功</small><b>{{ stats.ok }}</b></span>
        <span><small>匹配</small><b>{{ stats.planned }}</b></span>
        <span><small>跳过</small><b>{{ stats.skipped }}</b></span>
        <span :class="{ failed: stats.failed > 0 }"><small>失败</small><b>{{ stats.failed }}</b></span>
      </template>
    </div>

    <el-progress
      v-if="running"
      :percentage="100"
      :show-text="false"
      :indeterminate="true"
      :duration="3"
      class="log-progress"
    />

    <div class="log-toolbar">
      <el-radio-group v-model="filter" size="small">
        <el-radio-button value="all">全部</el-radio-button>
        <el-radio-button value="warn">警告</el-radio-button>
        <el-radio-button value="error">错误</el-radio-button>
      </el-radio-group>
      <span class="log-count">{{ filteredLogs.length }} 条</span>
      <div class="log-actions">
        <el-button size="small" @click="copyPath">{{ copied ? '已复制' : '复制路径' }}</el-button>
        <el-button size="small" :disabled="!logs.length" @click="emit('clear')">清空</el-button>
        <el-button size="small" :disabled="!hasResult" @click="emit('open')">打开目录</el-button>
      </div>
    </div>

    <el-scrollbar ref="scrollbarRef" class="log-box">
      <p v-if="!filteredLogs.length" class="log-empty">
        <span class="log-empty-icon" aria-hidden="true"><Tickets /></span>
        <strong>{{ logs.length ? '当前筛选下没有日志' : '暂无任务日志' }}</strong>
        <small>{{ logs.length ? '切换到「全部」查看其他级别的日志。' : taskKind === 'rag_export' ? '生成知识库包后，这里会实时显示整理进度、批次与错误。' : '解析公众号并开始下载后，这里会实时显示进度、警告与错误。' }}</small>
      </p>
      <div
        v-for="(item, index) in filteredLogs"
        :key="index"
        class="log-line"
        :class="String(item.level).toLowerCase()"
      >
        <span class="t">{{ item.time }}</span>
        <span class="m">{{ item.message }}</span>
      </div>
    </el-scrollbar>
  </el-card>
</template>
