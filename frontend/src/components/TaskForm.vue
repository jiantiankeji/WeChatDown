<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { ArrowDown, Close, Link, RefreshRight, Right, Star } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { addShortcut, deleteShortcut, getShortcuts, resolveSource } from '../lib/api'

const props = defineProps({ credentialsReady: { type: Boolean, default: false } })
const emit = defineEmits(['resolved', 'refresh-creds'])
const input = ref(null)
const bookmarks = ref(null)
const url = ref('')
const source = ref(null)
const loading = ref(false)
const error = ref('')
const favorites = ref([])
const favoriteBusy = ref(false)

function focus() {
  input.value?.focus()
}

defineExpose({ focus })

async function resolve() {
  if (loading.value) return
  if (!url.value.trim()) {
    focus()
    return
  }
  loading.value = true
  error.value = ''
  try {
    source.value = await resolveSource(url.value.trim())
    emit('resolved', source.value)
  } catch (exc) {
    error.value = exc.message || '解析链接失败'
    source.value = null
    emit('resolved', null)
  } finally {
    loading.value = false
  }
}

async function loadFavorites() {
  try {
    const data = await getShortcuts()
    favorites.value = data.items || []
  } catch {
    favorites.value = []
  }
}

async function useFavorite(item) {
  if (!item?.url || loading.value) return
  bookmarks.value?.hide()
  url.value = item.url
  source.value = null
  emit('resolved', null)
  await resolve()
}

async function saveFavorite() {
  if (!source.value?.url || favoriteBusy.value) return
  favoriteBusy.value = true
  try {
    const data = await addShortcut({
      name: source.value.name,
      url: source.value.url,
      biz: source.value.biz,
    })
    if (data.item) {
      const found = favorites.value.some((item) => item.id === data.item.id)
      favorites.value = found
        ? favorites.value.map((item) => item.id === data.item.id ? data.item : item)
        : [...favorites.value, data.item]
    }
    ElMessage.success('已加入收藏')
  } catch (exc) {
    ElMessage.error(exc.message || '收藏失败')
  } finally {
    favoriteBusy.value = false
  }
}

async function removeFavorite(item) {
  try {
    await deleteShortcut(item.id)
    favorites.value = favorites.value.filter((entry) => entry.id !== item.id)
  } catch (exc) {
    ElMessage.error(exc.message || '移除收藏失败')
  }
}

function reset() {
  url.value = ''
  source.value = null
  error.value = ''
  emit('resolved', null)
  focus()
}

function resizeEditor() {
  input.value?.resizeTextarea()
}

onMounted(() => {
  loadFavorites()
  window.addEventListener('resize', resizeEditor)
})
onBeforeUnmount(() => window.removeEventListener('resize', resizeEditor))
</script>

<template>
  <section class="surface source-card" aria-labelledby="source-heading">
    <div class="source-heading">
      <h2 id="source-heading"><el-icon><Link /></el-icon><label for="source-url">文章链接</label></h2>
      <span class="source-help">支持批量解析，每行一个链接</span>
      <el-popover ref="bookmarks" trigger="click" placement="bottom-end" :width="320" popper-class="favorites-popover">
        <template #reference>
          <el-button text :icon="Star" class="favorites-toggle">
            我的收藏<span v-if="favorites.length" class="count">{{ favorites.length }}</span>
            <el-icon><ArrowDown /></el-icon>
          </el-button>
        </template>
        <p v-if="!favorites.length" class="favorite-empty">解析文章后，点「收藏公众号」即可在这里快速打开。</p>
        <div v-else class="favorite-rows">
          <div v-for="item in favorites" :key="item.id" class="favorite-row">
            <button class="favorite-open" :disabled="loading" @click="useFavorite(item)">
              <strong>{{ item.name || '未命名公众号' }}</strong>
              <small>{{ item.biz || '点击解析收藏链接' }}</small>
            </button>
            <el-button text :icon="Close" title="移除收藏" :aria-label="'移除收藏 ' + item.name" @click="removeFavorite(item)" />
          </div>
        </div>
      </el-popover>
    </div>

    <div class="source-row">
      <div class="link-editor">
        <el-input
          id="source-url"
          ref="input"
          v-model="url"
          type="textarea"
          :autosize="{ minRows: 1, maxRows: 4 }"
          resize="none"
          :readonly="loading"
          :spellcheck="false"
          placeholder="粘贴微信公众号文章链接（支持多行）"
          aria-keyshortcuts="Control+Enter Meta+Enter"
          @keydown.ctrl.enter.prevent="resolve"
          @keydown.meta.enter.prevent="resolve"
        />
        <el-button v-if="url" text :icon="Close" :disabled="loading" aria-label="清空链接和列表" title="清空链接和列表" @click="reset" />
        <kbd v-else>Ctrl + Enter</kbd>
      </div>
      <el-button class="resolve-button" type="primary" :loading="loading" title="Ctrl + Enter" @click="resolve">
        {{ loading ? '正在解析' : '解析链接' }}<el-icon v-if="!loading"><Right /></el-icon>
      </el-button>
    </div>

    <el-alert v-if="error" :title="error" type="error" show-icon :closable="false">
      <template #default>
        <span v-if="!props.credentialsReady">请确认原文能在浏览器中正常打开。</span>
        <el-button link type="primary" :icon="RefreshRight" @click="emit('refresh-creds')">刷新凭据</el-button>
      </template>
    </el-alert>
    <div v-if="source" class="source-result" role="status">
      <strong>{{ source.name }}</strong>
      <span class="source-title" :title="source.title || source.url">{{ source.title || source.url }}</span>
      <span v-if="source.publish_time">{{ source.publish_time }}</span>
      <el-link v-if="source.url" :href="source.url" target="_blank" rel="noopener noreferrer" type="primary">打开原文 ↗</el-link>
      <el-button v-if="source.url" link type="primary" :icon="Star" :loading="favoriteBusy" @click="saveFavorite">收藏公众号</el-button>
      <el-button link :disabled="loading" @click="reset">重新输入</el-button>
    </div>
  </section>
</template>
