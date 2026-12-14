import { computed, onBeforeUnmount, reactive, ref } from 'vue'
import * as api from '../lib/api'

const STATUS_TEXT = {
  idle: '待开始',
  running: '下载中',
  done: '已完成',
  failed: '有失败',
  stopped: '已停止',
}

export function useTask() {
  const status = ref('idle')
  const kind = ref('download')
  const running = ref(false)
  const finished = ref(false)
  const elapsed = ref(null)
  const stats = reactive({ ok: 0, skipped: 0, failed: 0, planned: 0 })
  const logs = ref([])
  const error = ref('')
  const monitorNew = ref(0)
  const result = ref(null)

  const statusText = computed(() => {
    if (status.value === 'running' && kind.value === 'sync_db') return '同步中'
    if (status.value === 'running' && kind.value === 'rag_export') return '生成中'
    return STATUS_TEXT[status.value] || '待开始'
  })
  const processed = computed(
    () => stats.ok + stats.skipped + stats.failed + stats.planned,
  )

  let taskId = ''
  let closeStream = null
  let startedAt = 0

  function nowTime() {
    return new Date().toLocaleTimeString('zh-CN', { hour12: false })
  }

  function pushLog(item) {
    logs.value.push(item)
    if (logs.value.length > 2000) {
      logs.value.splice(0, logs.value.length - 2000)
    }
  }

  function reset() {
    logs.value = []
    result.value = null
    Object.assign(stats, { ok: 0, skipped: 0, failed: 0, planned: 0 })
    elapsed.value = null
  }

  function finish(item) {
    running.value = false
    finished.value = true
    status.value = item.status || 'done'
    if (item.stats) Object.assign(stats, item.stats)
    if (item.status === 'failed' && kind.value === 'rag_export' && !stats.failed) {
      stats.failed = 1
    }
    if (item.elapsed != null) {
      elapsed.value = item.elapsed
    } else if (startedAt) {
      elapsed.value = Math.round((Date.now() - startedAt) / 100) / 10
    }
    closeStream?.()
    closeStream = null
    pushLog({
      time: nowTime(),
      level: item.status === 'done' ? 'INFO' : 'WARNING',
      message: `任务结束（${statusText.value}${elapsed.value != null ? `，用时 ${elapsed.value} 秒` : ''}）`,
    })
  }

  async function start(payload) {
    kind.value = 'download'
    return run(api.startTask, payload)
  }

  async function startSyncDb(payload = {}) {
    kind.value = 'sync_db'
    return run(api.startSyncDb, payload)
  }

  async function startMonitor(payload = {}) {
    kind.value = 'monitor'
    return run(api.startMonitor, payload)
  }

  async function startRagExport(payload = {}) {
    kind.value = 'rag_export'
    return run(api.ragExport, payload)
  }

  async function run(request, payload) {
    error.value = ''
    reset()
    monitorNew.value = 0
    running.value = true
    finished.value = false
    status.value = 'running'
    startedAt = Date.now()

    try {
      const data = await request(payload)
      taskId = data.task_id
      closeStream = api.streamTask(taskId, {
        onLog: pushLog,
        onStatus: finish,
        onEvent: handleEvent,
      })
    } catch (exc) {
      error.value = exc.message
      running.value = false
      status.value = 'idle'
    }
  }

  function handleEvent(item) {
    if (item.type === 'result') {
      const data = item.result || null
      result.value = data
      if (data && kind.value === 'rag_export') {
        Object.assign(stats, {
          ok: Number(data.total) || 0,
          planned: Number(data.batches) || 0,
          skipped: Number(data.skipped_low_value) || 0,
          failed: 0,
        })
        pushLog({
          time: item.time || nowTime(),
          level: 'INFO',
          message: `知识库包已生成：${data.total || 0} 篇，${data.batches || 0} 个批次，输出到 ${data.out || ''}`,
        })
      }
      return
    }
    if (item.type === 'monitor_result') {
      monitorNew.value = item.new || 0
      pushLog({
        time: item.time || nowTime(),
        level: 'INFO',
        message: `检查完成：新文章 ${monitorNew.value} 篇（监测 ${item.shortcuts || 0} 个公众号）`,
      })
    }
  }

  async function stop() {
    if (!taskId) return
    try {
      await api.stopTask(taskId)
      pushLog({
        time: nowTime(),
        level: 'WARNING',
        message: '已请求停止，当前文章完成后退出…',
      })
    } catch (exc) {
      error.value = exc.message
    }
  }

  function clearLogs() {
    logs.value = []
  }

  function appendLog(item) {
    pushLog({
      time: item.time || nowTime(),
      level: item.level || 'INFO',
      message: String(item.message || ''),
    })
  }

  onBeforeUnmount(() => {
    closeStream?.()
    closeStream = null
  })

  return {
    status,
    kind,
    statusText,
    running,
    finished,
    elapsed,
    stats,
    processed,
    logs,
    error,
    monitorNew,
    result,
    start,
    startSyncDb,
    startMonitor,
    startRagExport,
    stop,
    clearLogs,
    appendLog,
  }
}
