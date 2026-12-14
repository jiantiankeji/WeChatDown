<script setup>
import { reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { getIntegrationSettings, saveIntegrationSettings, testIntegration } from '../lib/api'

const props = defineProps({
  visible: { type: Boolean, default: false },
  busy: { type: Boolean, default: false },
})
const emit = defineEmits(['close', 'resync'])

const loading = ref(false)
const saving = ref(false)
const resyncing = ref(false)
const testing = ref('')
const activeTab = ref('database')
const database = reactive({
  host: '', port: 3306, user: '', database: '', password: '', password_configured: false, clear_password: false,
})
const oss = reactive({
  endpoint: 'https://oss-cn-hangzhou.aliyuncs.com', bucket: '', prefix: '',
  access_key_id: '', access_key_secret: '', access_key_configured: false, secret_configured: false,
  clear_access_key: false, clear_secret: false,
})

async function load() {
  loading.value = true
  try {
    const data = await getIntegrationSettings()
    Object.assign(database, data.database || {}, { password: '', clear_password: false })
    Object.assign(oss, data.oss || {}, {
      access_key_id: '', access_key_secret: '', clear_access_key: false, clear_secret: false,
    })
  } catch (error) {
    ElMessage.error(error.message || '读取连接设置失败')
  } finally {
    loading.value = false
  }
}

async function save() {
  saving.value = true
  try {
    const data = await saveIntegrationSettings({
      database: { ...database },
      oss: { ...oss },
    })
    Object.assign(database, data.database || {}, { password: '', clear_password: false })
    Object.assign(oss, data.oss || {}, {
      access_key_id: '', access_key_secret: '', clear_access_key: false, clear_secret: false,
    })
    ElMessage.success('连接设置已保存在本机')
  } catch (error) {
    ElMessage.error(error.message || '保存连接设置失败')
  } finally {
    saving.value = false
  }
}

async function test(kind) {
  testing.value = kind
  try {
    const config = kind === 'database' ? { ...database } : { ...oss }
    const data = await testIntegration(kind, config)
    ElMessage.success(data.message || '连接成功')
  } catch (error) {
    ElMessage.error(error.message || '连接测试失败')
  } finally {
    testing.value = ''
  }
}

async function resyncDatabase() {
  if (props.busy) {
    ElMessage.warning('当前有任务正在运行，请等待任务结束后再同步')
    return
  }
  resyncing.value = true
  try {
    // 先保存当前表单，保证刚重新输入的数据库密码立即用于这次同步。
    const data = await saveIntegrationSettings({
      database: { ...database },
      oss: { ...oss },
    })
    Object.assign(database, data.database || {}, { password: '', clear_password: false })
    Object.assign(oss, data.oss || {}, {
      access_key_id: '', access_key_secret: '', clear_access_key: false, clear_secret: false,
    })
    if (!data.database?.password_configured) {
      ElMessage.warning('请先填写并保存数据库密码，再重新同步')
      return
    }
    ElMessage.success('已开始仅同步数据库（不会重新下载文章）')
    emit('resync')
  } catch (error) {
    ElMessage.error(error.message || '无法启动数据库同步')
  } finally {
    resyncing.value = false
  }
}

watch(
  () => props.visible,
  (visible) => { if (visible) load() },
)
</script>

<template>
  <el-dialog
    :model-value="visible"
    title="连接与存储设置"
    width="620px"
    append-to-body
    :close-on-click-modal="false"
    @update:model-value="(value) => { if (!value) emit('close') }"
  >
    <div v-loading="loading" class="integration-settings">
      <el-tabs v-model="activeTab">
        <el-tab-pane label="数据库" name="database">
          <p class="integration-intro">配置文章同步使用的 MySQL 连接。连接参数和密码只保存在本机数据目录。</p>
          <el-form label-position="top" class="integration-form">
            <div class="integration-grid">
              <el-form-item label="主机地址">
                <el-input v-model="database.host" placeholder="例如 127.0.0.1" autocomplete="off" />
              </el-form-item>
              <el-form-item label="端口">
                <el-input-number v-model="database.port" :min="1" :max="65535" controls-position="right" />
              </el-form-item>
              <el-form-item label="用户名">
                <el-input v-model="database.user" autocomplete="username" />
              </el-form-item>
              <el-form-item label="数据库名">
                <el-input v-model="database.database" autocomplete="off" />
              </el-form-item>
            </div>
            <el-form-item label="密码">
              <el-input
                v-model="database.password"
                type="password"
                show-password
                autocomplete="new-password"
                :placeholder="database.password_configured ? '已保存密码，留空保持不变' : '输入数据库密码'"
              />
            </el-form-item>
            <el-checkbox v-if="database.password_configured" v-model="database.clear_password">
              清除本机已保存的密码
            </el-checkbox>
          </el-form>
          <div class="integration-actions">
            <span class="integration-state">
              {{ database.password_configured ? '密码已保存' : '尚未配置密码' }}
            </span>
            <el-button :loading="testing === 'database'" @click="test('database')">测试连接</el-button>
            <el-button type="primary" :loading="saving" @click="save">保存设置</el-button>
          </div>
          <div class="integration-resync">
            <div class="integration-resync-copy">
              <strong>数据库重新同步</strong>
              <span>只把本地已下载的文章补录到 MySQL，不会重新下载文章。修改密码后可直接点右侧按钮，先保存当前连接再同步。</span>
            </div>
            <el-button
              type="success"
              plain
              :loading="resyncing"
              :disabled="busy || saving || resyncing"
              @click="resyncDatabase"
            >
              仅同步到数据库（不下载）
            </el-button>
          </div>
        </el-tab-pane>

        <el-tab-pane label="对象存储 OSS" name="oss">
          <p class="integration-intro">可选配置 OSS，用于把下载的本地图片上传到对象存储。</p>
          <el-form label-position="top" class="integration-form">
            <el-form-item label="Endpoint">
              <el-input v-model="oss.endpoint" placeholder="https://oss-cn-hangzhou.aliyuncs.com" />
            </el-form-item>
            <div class="integration-grid">
              <el-form-item label="Bucket">
                <el-input v-model="oss.bucket" autocomplete="off" />
              </el-form-item>
              <el-form-item label="对象前缀">
                <el-input v-model="oss.prefix" placeholder="可选，例如 articles/images" autocomplete="off" />
              </el-form-item>
            </div>
            <el-form-item label="Access Key ID">
              <el-input
                v-model="oss.access_key_id"
                autocomplete="off"
                :placeholder="oss.access_key_configured ? '已保存，留空保持不变' : '输入 Access Key ID'"
              />
            </el-form-item>
            <el-form-item label="Access Key Secret">
              <el-input
                v-model="oss.access_key_secret"
                type="password"
                show-password
                autocomplete="new-password"
                :placeholder="oss.secret_configured ? '已保存，留空保持不变' : '输入 Access Key Secret'"
              />
            </el-form-item>
            <div class="secret-clears">
              <el-checkbox v-if="oss.access_key_configured" v-model="oss.clear_access_key">清除 Access Key ID</el-checkbox>
              <el-checkbox v-if="oss.secret_configured" v-model="oss.clear_secret">清除 Access Key Secret</el-checkbox>
            </div>
          </el-form>
          <div class="integration-actions">
            <span class="integration-state">
              {{ oss.access_key_configured && oss.secret_configured ? '密钥已保存' : '尚未完整配置密钥' }}
            </span>
            <el-button :loading="testing === 'oss'" @click="test('oss')">测试连接</el-button>
            <el-button type="primary" :loading="saving" @click="save">保存设置</el-button>
          </div>
        </el-tab-pane>
      </el-tabs>
    </div>
  </el-dialog>
</template>
