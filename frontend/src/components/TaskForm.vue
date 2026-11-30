<script setup>
import { onMounted, ref } from 'vue'
import { Close, Link, RefreshRight, Star } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { addShortcut, deleteShortcut, getShortcuts, resolveSource } from '../lib/api'

const props = defineProps({ credentialsReady: { type: Boolean, default: false } })
const emit = defineEmits(['resolved', 'refresh-creds'])
const url = ref('')
const source = ref(null)
const loading = ref(false)
const error = ref('')
const favorites = ref([])
const favoriteBusy = ref(false)

async function resolve() {
  if (!url.value.trim() || loading.value) return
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
  if (!item?.url) return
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
}

onMounted(loadFavorites)
</script>

<template>
  <el-card shadow="never" class="form-card flow-card source-card">
    <template #header>
      <div class="card-title">
        <div class="list-title-group">
          <span class="step-number">01</span>
          <span class="title-group">
            <span class="title">解析公众号</span>
            <span class="title-sub">粘贴文章链接</span>
          </span>
        </div>
      </div>
    </template>
    <p class="flow-hint">粘贴任意一篇公众号文章链接，系统会识别公众号并读取文章列表。</p>
    <el-input
      v-model="url"
      type="textarea"
      :rows="4"
      resize="none"
      placeholder="https://mp.weixin.qq.com/s/..."
      @keydown.ctrl.enter.prevent="resolve"
      @keydown.meta.enter.prevent="resolve"
    />
    <div class="field-hint">
      <span>支持 mp.weixin.qq.com 文章链接</span>
      <span><kbd>Ctrl</kbd> / <kbd>⌘</kbd> + <kbd>Enter</kbd> 解析</span>
    </div>
    <el-button class="resolve-button" type="primary" :icon="Link" :loading="loading" :disabled="!url.trim()" @click="resolve">
      {{ loading ? '正在解析…' : '解析文章链接' }}
    </el-button>

    <el-alert v-if="error" :title="error" type="error" show-icon :closable="false" class="flow-alert">
      <template #default>
        <div class="source-error-actions">
          <span v-if="!props.credentialsReady">如果文章链接包含有效凭据，可先刷新凭据再重试。</span>
          <el-button link type="primary" :icon="RefreshRight" @click="emit('refresh-creds')">刷新凭据</el-button>
        </div>
      </template>
    </el-alert>

    <div v-if="source" class="source-result">
      <div class="source-result-top">
        <span class="source-label">已识别公众号</span>
        <div class="source-result-actions">
          <el-button link :icon="Star" :loading="favoriteBusy" @click="saveFavorite">收藏</el-button>
          <el-button link @click="reset">重新输入</el-button>
        </div>
      </div>
      <strong>{{ source.name }}</strong>
      <span class="source-title">{{ source.title || source.url }}</span>
      <span v-if="source.publish_time" class="source-date">{{ source.publish_time }}</span>
      <el-link :href="source.url" target="_blank" rel="noopener noreferrer" type="primary">打开原文 ↗</el-link>
    </div>

    <section class="favorite-list" aria-label="收藏公众号">
      <div class="favorite-heading">
        <span>收藏公众号</span>
        <span class="favorite-count">{{ favorites.length }}</span>
      </div>
      <div v-if="!favorites.length" class="favorite-empty">解析文章后，可将常用公众号收藏在这里。</div>
      <div v-else class="favorite-rows">
        <div v-for="item in favorites" :key="item.id" class="favorite-row">
          <el-button class="favorite-open" text @click="useFavorite(item)">
            <span class="favorite-copy">
              <strong>{{ item.name || '未命名公众号' }}</strong>
              <small>{{ item.biz ? `公众号 · ${item.biz}` : '点击解析收藏链接' }}</small>
            </span>
          </el-button>
          <el-button class="favorite-remove" text :icon="Close" title="移除收藏" @click="removeFavorite(item)" />
        </div>
      </div>
    </section>
  </el-card>
</template>
