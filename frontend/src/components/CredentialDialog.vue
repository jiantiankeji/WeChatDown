<script setup>
import { ref, watch } from 'vue'
import { clearCredentials, saveCredentials } from '../lib/api'

const props = defineProps({ visible: { type: Boolean, default: false } })
const emit = defineEmits(['close', 'saved'])

const url = ref('')
const uin = ref('')
const key = ref('')
const passTicket = ref('')
const error = ref('')
const busy = ref(false)

async function save() {
  error.value = ''
  busy.value = true
  try {
    const data = await saveCredentials({
      url: url.value.trim(),
      uin: uin.value.trim(),
      key: key.value.trim(),
      pass_ticket: passTicket.value.trim(),
    })
    emit('saved', data)
  } catch (exc) {
    error.value = exc.message
  } finally {
    busy.value = false
  }
}

async function clear() {
  error.value = ''
  busy.value = true
  try {
    const data = await clearCredentials()
    emit('saved', data)
  } catch (exc) {
    error.value = exc.message
  } finally {
    busy.value = false
  }
}

watch(
  () => props.visible,
  (open) => {
    if (open) error.value = ''
  },
)
</script>

<template>
  <el-dialog
    :model-value="visible"
    title="手动凭据"
    width="560px"
    append-to-body
    @update:model-value="(value) => { if (!value) emit('close') }"
  >
    <el-alert type="info" :closable="false" show-icon class="cred-tip">
      自动扫描的 key 失效时可用这里手动传入：在微信中打开任意一篇公众号文章，复制地址栏完整链接（含
      <code>uin</code>、<code>key</code> 参数）粘贴到下面。
    </el-alert>

    <el-form label-position="top">
      <el-form-item label="文章链接">
        <el-input
          v-model="url"
          type="textarea"
          :rows="3"
          resize="none"
          placeholder="https://mp.weixin.qq.com/s?...&uin=...&key=...&pass_ticket=..."
          @input="error = ''"
        />
      </el-form-item>
      <div class="cred-grid">
        <el-form-item label="uin">
          <el-input v-model="uin" placeholder="纯数字，如 1312345678" />
        </el-form-item>
        <el-form-item label="key">
          <el-input v-model="key" placeholder="16-64 位十六进制" />
        </el-form-item>
        <el-form-item label="pass_ticket">
          <el-input v-model="passTicket" placeholder="可留空" />
        </el-form-item>
      </div>
    </el-form>

    <el-alert v-if="error" :title="error" type="error" show-icon :closable="false" />

    <p class="form-tip">
      凭据保存在本机 <code>data/credentials.json</code>，优先于自动扫描；点“清除”可恢复自动扫描。
    </p>

    <template #footer>
      <el-button :disabled="busy" @click="clear">清除</el-button>
      <el-button @click="emit('close')">取消</el-button>
      <el-button type="primary" :loading="busy" @click="save">保存</el-button>
    </template>
  </el-dialog>
</template>
