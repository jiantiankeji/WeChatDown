<script setup>
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { FolderOpened } from '@element-plus/icons-vue'
import { pickDirectory } from '../lib/api'

const visible = defineModel({ type: Boolean })
const props = defineProps({
  source: Object,
  defaults: { type: Object, required: true },
})
const emit = defineEmits(['start'])
const mode = ref('monitor')
const root = ref('')
const biz = ref('')
const pages = ref(1)
const start = ref(1)
const max = ref(20)
const minutes = ref(30)
const repeat = ref(false)
const sync = ref(false)
const action = ref('reindex')
const criteria = ref('')
const dates = ref(null)
const original = ref(false)
const limit = ref(0)
const actions = [
  ['reindex', '重建归档索引', '扫描已归档的文章，重建索引、清单和语料库。执行前备份原索引。'],
  ['organize', '整理平铺文章', '移动文件名含 [日期-时间] 的文章和关联媒体，无法匹配的媒体放入 _orphan。'],
  ['repair', '归位孤立媒体', '将 _orphan 中可匹配的图片、视频和封面移回文章目录，并刷新索引。'],
  ['fix-hidden', '修复空白页面', '备份并修复隐藏正文的 HTML，如已有 PDF 则重新打印。'],
  ['sync', '预览与补录数据库', '查询 MySQL，补录缺少的文章并修复异常封面。'],
  ['fill-covers', '补全数据库封面', '仅更新空封面，优先选择本地正文配图，其次使用数据库正文配图。'],
]
const description = computed(() => actions.find(([id]) => id === action.value)?.[2])
const maintenance = computed(() => mode.value === 'maintenance')
const database = computed(() => ['sync', 'fill-covers'].includes(action.value))
const history = computed(() => mode.value === 'download')

watch(visible, (open) => {
  if (!open) return
  root.value = props.defaults.out
  biz.value = props.source?.biz || ''
  repeat.value = false
  sync.value = false
})
async function browse() {
  try {
    const result = await pickDirectory(root.value)
    if (result.path) root.value = result.path
  } catch (e) { ElMessage.error(e.message) }
}

function submit(apply) {
  const path = root.value.trim()
  if (!path) return ElMessage.warning('请选择归档目录')
  if (history.value && !biz.value.trim()) return ElMessage.warning('请先解析公众号或填写公众号标识')
  if (!maintenance.value && !props.defaults.formats.length) return ElMessage.warning('请先选择下载格式')
  const payload = maintenance.value
    ? { root: path, action: action.value, limit: limit.value, apply }
    : {
        ...props.defaults, root: path, out: path, dry_run: !apply,
        sync_db: sync.value && apply, keywords: criteria.value, original_only: original.value,
        since: dates.value?.[0] || '', until: dates.value?.[1] || '',
        pages: pages.value || 1, max_articles: max.value || 20,
        loop: !history.value && repeat.value && apply ? (minutes.value || 30) * 60 : 0,
        ...(history.value ? { biz: biz.value.trim(), start_page: start.value || 1,
          end_page: (start.value || 1) + (pages.value || 1) - 1 } : {}),
      }
  emit('start', mode.value, payload)
  visible.value = false
}
</script>

<template>
  <el-dialog v-model="visible" title="批量任务与归档维护" width="576px" append-to-body :close-on-click-modal="false">
    <el-tabs v-model="mode">
      <el-tab-pane label="收藏监测" name="monitor" />
      <el-tab-pane label="历史批量下载" name="download" />
      <el-tab-pane label="归档维护" name="maintenance" />
    </el-tabs>
    <el-form label-position="top" class="integration-form tools-form">
      <el-form-item label="归档目录">
        <div class="rag-out-row">
          <el-input v-model="root" />
          <el-button :icon="FolderOpened" title="选择目录" @click="browse" />
        </div>
      </el-form-item>
      <template v-if="maintenance">
        <el-form-item label="操作">
          <el-select v-model="action">
            <el-option v-for="[key, label] of actions" :key="key" :value="key" :label="label" />
          </el-select>
        </el-form-item>
        <el-form-item v-if="database" label="最多处理篇数（0 为全部）">
          <el-input-number v-model="limit" :min="0" :precision="0" />
        </el-form-item>
        <p class="tool-description">{{ description }}</p>
        <p v-if="database" class="tool-description">仅预览时不会写入数据库或上传文件。执行时如已配置 OSS，将上传本地图片。</p>
      </template>
      <template v-else>
        <el-form-item v-if="history" label="公众号标识（__biz）">
          <el-input v-model="biz" placeholder="自动使用已解析的公众号，也可直接输入" />
        </el-form-item>
        <div class="tools-grid">
          <el-form-item v-if="history" label="起始页">
            <el-input-number v-model="start" :min="1" :precision="0" />
          </el-form-item>
          <el-form-item :label="history ? '读取页数' : '每个收藏检查页数'">
            <el-input-number v-model="pages" :min="1" :precision="0" />
          </el-form-item>
          <el-form-item :label="history ? '最多下载篇数' : '每轮最多下载篇数'">
            <el-input-number v-model="max" :min="1" :precision="0" />
          </el-form-item>
          <el-form-item v-if="!history" label="定时间隔（分钟）">
            <el-input-number v-model="minutes" :min="1" :max="1440" :disabled="!repeat" :precision="0" />
          </el-form-item>
        </div>
        <el-form-item label="标题关键词">
          <el-input v-model="criteria" clearable placeholder="多个词用逗号分隔，匹配任意一个即可" />
        </el-form-item>
        <el-form-item label="发布日期">
          <el-date-picker v-model="dates" type="daterange" value-format="YYYY-MM-DD" start-placeholder="开始日期" end-placeholder="结束日期" />
        </el-form-item>
        <el-checkbox v-if="!history" v-model="repeat">定时监测</el-checkbox>
        <el-checkbox v-model="original">仅原创</el-checkbox>
        <el-checkbox v-model="sync">下载后同步数据库</el-checkbox>
        <p class="tool-description">需要凭据（自动扫描微信进程与缓存，或使用手动凭据）。沿用下载配置中的格式、媒体、阅读量和网络设置。{{ history ? '' : '检查收藏中的公众号，跳过已归档文章。定时监测需要保持应用运行。' }}</p>
      </template>
    </el-form>
    <template #footer>
      <el-button @click="visible = false">取消</el-button>
      <el-button @click="submit(false)">仅预览</el-button>
      <el-button type="primary" @click="submit(true)">{{ maintenance ? '执行维护' : history ? '开始下载' : repeat ? '启动定时监测' : '检查并下载' }}</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.tools-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; }
.tools-grid .el-input-number { width: 100%; }
.tool-description { margin: 10px 0 0; color: var(--ink-soft); line-height: 1.75; font-size: 13px; }
@media (max-width: 560px) {
  .tools-grid { grid-template-columns: minmax(0, 1fr); gap: 0; }
}
</style>
