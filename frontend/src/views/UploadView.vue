<script setup>
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import AppIcon from '../components/AppIcon.vue'
import { apiFetch } from '../lib/api'
import { notify } from '../lib/toast'

const router = useRouter()
const fileInput = ref(null)
const isDragOver = ref(false)
const files = ref([])
const recognizing = ref(false)
const interfaceNotice = ref('')

const canRecognize = computed(() => files.value.length > 0 && !recognizing.value)
const recognizedFiles = computed(() => files.value.filter((f) => f.result))
const hasResults = computed(() => recognizedFiles.value.length > 0)

function addFiles(fileList) {
  for (const file of fileList) {
    if (!file.type.startsWith('image/')) continue
    const reader = new FileReader()
    reader.onload = (event) => {
      files.value.push({
        file,
        preview: event.target.result,
        status: 'pending',
        result: null,
        confirmed: false,
      })
    }
    reader.readAsDataURL(file)
  }
}

function onFileChange(event) {
  addFiles(event.target.files || [])
  event.target.value = ''
}

function onDrop(event) {
  isDragOver.value = false
  addFiles(event.dataTransfer.files || [])
}

function onPaste(event) {
  const items = [...(event.clipboardData?.items || [])]
  const imageFiles = items
    .filter((item) => item.kind === 'file' && item.type.startsWith('image/'))
    .map((item) => item.getAsFile())
    .filter(Boolean)
  if (imageFiles.length) addFiles(imageFiles)
}

async function recognize() {
  if (!files.value.length) {
    notify('请先放入一张纹样图片', 'warning')
    return
  }

  recognizing.value = true
  interfaceNotice.value = ''
  try {
    for (const item of files.value) {
      const form = new FormData()
      form.append('file', item.file)
      const data = await apiFetch('/api/recognize', {
        method: 'POST',
        body: form,
      })
      // 格式化置信度为百分比
      data.predictions = data.predictions.map(p => ({
        ...p,
        confidencePercent: (p.confidence * 100).toFixed(1)
      }))
      item.result = data
      item.status = 'done'
    }
    notify('识别完成', 'success')
  } catch (error) {
    interfaceNotice.value = `识别失败：${error.message}`
    notify('识别请求失败', 'error')
  } finally {
    recognizing.value = false
  }
}

// 确认后写回后端，个人中心的「上传记录」里能看到这条留档的最终标签
async function confirmResult(item) {
  if (item.confirmed) return
  const recordId = item.result?.recordId
  if (!recordId) {
    item.confirmed = true
    notify('已确认（登录后会写入个人主页）', 'success')
    return
  }
  try {
    await apiFetch(`/api/me/recognitions/${recordId}/confirm`, {
      method: 'POST',
      body: JSON.stringify({ label: item.result.topLabel }),
    })
    item.confirmed = true
    notify('已确认识别结果，可在个人主页回看', 'success')
  } catch (error) {
    notify(`确认失败：${error.message}`, 'error')
  }
}

function goDetail(id) {
  router.push(`/patterns/${id}`)
}

function removeFile(index) {
  files.value.splice(index, 1)
}

function reupload() {
  files.value = []
  interfaceNotice.value = ''
  fileInput.value?.click()
}
</script>

<template>
  <div class="page upload-page" @paste.prevent="onPaste">
    <div class="container">
      <header class="page-head">
        <div>
          <p class="page-kicker">IMAGE ENTRY / 图像入档</p>
          <h1 class="page-title">上传识别</h1>
        </div>
        <p class="page-subtitle">
          放入一张纹样图片，识别其类型。支持点击选择、拖拽文件，或直接粘贴剪贴板图片。
        </p>
      </header>

      <div class="upload-layout">
        <section class="upload-main">
          <input ref="fileInput" type="file" accept="image/*" multiple hidden @change="onFileChange" />
          <div
            class="dropzone"
            :class="{ 'is-dragging': isDragOver, 'has-image': files.length > 0 }"
            @dragover.prevent="isDragOver = true"
            @dragleave.prevent="isDragOver = false"
            @drop.prevent="onDrop"
          >
            <template v-if="!files.length">
              <button class="dropzone__empty" @click="fileInput?.click()">
                <span class="dropzone__icon"><AppIcon name="upload" :size="28" /></span>
                <strong>把纹样图片放到这里</strong>
                <span>点击选择文件，或拖拽 / Ctrl+V 粘贴</span>
                <small>JPG、PNG、WEBP；可一次放入多张</small>
              </button>
            </template>
            <template v-else>
              <img :src="files[0].preview" :alt="files[0].file.name" class="dropzone__preview" />
              <div class="dropzone__actions">
                <button class="btn btn--primary" :disabled="!canRecognize" @click="recognize">
                  {{ recognizing ? '识别中…' : '开始识别' }}
                </button>
                <button class="text-link" @click="reupload">
                  <AppIcon name="upload" :size="16" />
                  重新上传
                </button>
              </div>
            </template>
          </div>

          <div v-if="interfaceNotice" class="interface-note">{{ interfaceNotice }}</div>
        </section>

        <aside class="upload-aside">
          <div class="result-panel">
            <p class="eyebrow">RESULTS / 识别结果</p>
            <h2 class="result-panel__title">识别结果与相似推荐</h2>

            <div v-if="!hasResults" class="result-empty">
              上传图片并点击「开始识别」后，候选标签（Top3）与同类型馆藏纹样会显示在这里。
            </div>

            <article v-for="(item, index) in recognizedFiles" :key="index" class="result-card">
              <div class="result-card__head">
                <img :src="item.preview" :alt="item.file.name" class="result-thumb" />
                <strong :title="item.file.name">{{ item.file.name }}</strong>
              </div>

              <div class="result-label">识别候选标签（Top3）</div>
              <div class="chip-row">
                <span class="chip is-active" v-for="(pred, pIdx) in item.result.predictions" :key="pred.label" :class="{'chip--muted': pIdx !== 0}">
                  {{ pred.label }}
                  <span class="confidence">{{ pred.confidencePercent }}%</span>
                </span>
              </div>
              <div class="result-actions">
                <button class="text-link" @click="confirmResult(item)">
                  <AppIcon name="check" :size="14" />
                  确认结果
                </button>
                <span v-if="item.confirmed" class="confirmed-mark">已确认</span>
              </div>
              <p class="result-archive">
                {{ item.result.recordId ? '已存入个人主页 · 上传记录' : '登录后识别结果会自动存入个人主页' }}
              </p>

              <div v-if="item.result.matches?.length" class="match-section">
                <div class="result-label">同类型馆藏纹样</div>
                <div class="match-list">
                  <button
                    v-for="match in item.result.matches.slice(0,4)"
                    :key="match.id"
                    class="match-item"
                    @click="goDetail(match.id)"
                  >
                    <img v-if="match.image" :src="match.image" :alt="match.name" />
                    <span class="match-name">{{ match.name }}</span>
                  </button>
                </div>
              </div>
            </article>
          </div>
        </aside>
      </div>
    </div>
  </div>
</template>

<style scoped>
.upload-page {
  padding-top: 44px;
}

.upload-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: 40px;
  align-items: stretch;
}

.upload-main {
  display: flex;
  flex-direction: column;
}

.dropzone {
  display: grid;
  flex: 1;
  width: 100%;
  min-height: 330px;
  place-items: center;
  align-content: center;
  gap: 9px;
  border: 1px dashed var(--line);
  border-radius: var(--radius);
  background: rgba(242, 241, 236, 0.52);
  color: var(--ink-soft);
  text-align: center;
  transition: border-color 0.3s var(--ease), background 0.3s var(--ease);
}

.dropzone:hover,
.dropzone.is-dragging {
  border-color: var(--terracotta);
  background: rgba(49, 87, 97, 0.12);
}

.dropzone__empty {
  display: grid;
  width: 100%;
  min-height: 330px;
  place-items: center;
  align-content: center;
  gap: 9px;
  border: 0;
  background: transparent;
  color: inherit;
  text-align: center;
  cursor: pointer;
}

.dropzone.has-image {
  display: flex;
  flex-direction: column;
  padding: 16px;
  gap: 14px;
}

.dropzone__preview {
  flex: 1 1 0;
  width: 100%;
  height: 0;
  min-height: 0;
  border-radius: var(--radius-sm);
  object-fit: contain;
  background: rgba(0, 0, 0, 0.04);
}

.dropzone__actions {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 18px;
}

.dropzone__icon {
  display: grid;
  width: 58px;
  height: 58px;
  margin-bottom: 7px;
  place-items: center;
  border: 1px solid var(--line);
  border-radius: 50%;
  color: var(--terracotta);
}

.dropzone strong {
  font-family: var(--serif);
  font-size: 22px;
  font-weight: 500;
}

.dropzone span:not(.dropzone__icon) {
  font-size: 18px;
}

.dropzone small {
  color: var(--ink-mute);
  font-size: 18px;
}

.file-section {
  margin-top: 38px;
}

.file-section__head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 18px;
  padding-bottom: 13px;
  border-bottom: 1px solid var(--line);
}

.file-section__head h2 {
  margin-top: 5px;
  font-family: var(--serif);
  font-size: 23px;
  font-weight: 500;
}

.interface-note {
  margin-top: 14px;
  padding: 10px 13px;
  border-left: 2px solid var(--ochre);
  background: rgba(106, 139, 147, 0.14);
  color: var(--ink-soft);
  font-size: 18px;
  line-height: 1.7;
}

.file-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
  padding-top: 17px;
}

.file-card {
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: rgba(242, 241, 236, 0.56);
}

.file-card__image {
  position: relative;
}

.file-card__image img {
  width: 100%;
  aspect-ratio: 4 / 3;
  object-fit: cover;
}

.demo-badge {
  position: absolute;
  top: 9px;
  left: 9px;
  padding: 3px 6px;
  border-radius: 3px;
  background: var(--ochre);
  color: var(--paper-soft);
  font-size: 18px;
}

.file-card__body {
  padding: 12px;
}

.file-card__title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.file-card__title strong {
  overflow: hidden;
  font-size: 18px;
  font-weight: 500;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.remove-btn {
  display: grid;
  flex: 0 0 auto;
  width: 22px;
  height: 22px;
  place-items: center;
  border: 0;
  background: transparent;
  color: var(--ink-mute);
}

.file-card__status {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  margin-top: 8px;
  color: var(--ink-mute);
  font-size: 18px;
}

.result-label {
  margin: 9px 0 7px;
  color: var(--ink-mute);
  font-size: 18px;
}

.result-actions {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-top: 10px;
  font-size: 18px;
}

.result-actions .text-link {
  padding: 0;
  border: 0;
  background: transparent;
}

.confirmed-mark {
  color: var(--accent-strong);
}

.result-archive {
  margin-top: 6px;
  color: var(--ink-mute);
  font-size: 13px;
}

.chip .confidence {
  margin-left: 4px;
  opacity: 0.8;
  font-size: 0.9em;
}

.match-section {
  margin-top: 14px;
  padding-top: 12px;
  border-top: 1px solid var(--line);
}

.match-list {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 8px;
}

.match-item {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 4px;
  border: 1px solid var(--line);
  border-radius: 4px;
  background: white;
  text-align: left;
  cursor: pointer;
}

.match-item img {
  width: 100%;
  aspect-ratio: 1;
  object-fit: cover;
  border-radius: 2px;
}

.match-name {
  font-size: 12px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--ink-soft);
}

.upload-aside {
  display: grid;
  gap: 24px;
  align-items: stretch;
}

.result-panel {
  padding-top: 17px;
  border-top: 4px solid var(--moss);
}

.result-panel__title {
  margin: 7px 0 13px;
  font-family: var(--serif);
  font-size: 20px;
  font-weight: 500;
  line-height: 1.5;
}

.result-empty {
  padding: 14px;
  border: 1px dashed var(--line);
  border-radius: var(--radius-sm);
  background: rgba(242, 241, 236, 0.52);
  color: var(--ink-mute);
  font-size: 16px;
  line-height: 1.8;
}

.result-card {
  margin-top: 16px;
  padding: 12px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: rgba(242, 241, 236, 0.56);
}

.result-card__head {
  display: flex;
  align-items: center;
  gap: 10px;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--line);
}

.result-card__head strong {
  overflow: hidden;
  font-size: 15px;
  font-weight: 500;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.result-thumb {
  width: 44px;
  height: 44px;
  flex: 0 0 auto;
  border-radius: 4px;
  object-fit: cover;
}

.file-card__status--done {
  color: var(--accent-strong);
}

@media (max-width: 900px) {
  .upload-layout {
    grid-template-columns: 1fr;
    gap: 38px;
  }

  .upload-aside {
    grid-template-columns: 1fr;
    gap: 24px;
  }
}

@media (max-width: 580px) {
  .file-grid,
  .upload-aside {
    grid-template-columns: 1fr;
  }
}
</style>
