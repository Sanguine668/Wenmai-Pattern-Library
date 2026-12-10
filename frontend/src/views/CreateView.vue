<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import AppIcon from '../components/AppIcon.vue'
import { apiAsset, apiFetch } from '../lib/api'
import { motifIndex } from '../data/patterns'
import { notify } from '../lib/toast'

const modes = [
  { id: 'basic', no: '01', label: '基础纹样', note: '纯色底 / 透明底', description: '把主题、构成和颜色定下来，生成可继续使用的纹样素材。' },
  { id: 'wallpaper', no: '02', label: '壁纸创作', note: '手机 / 桌面 / 平板', description: '围绕一个纹样主题，生成有完整画面的壁纸。' },
  { id: 'product', no: '03', label: '产品应用', note: '上传产品 / 四角贴合', description: '上传你的产品照片，框出可印面，把纹样按透视贴合到产品上。' },
]

const styles = ['新中式', '水墨', '青花', '鎏金', '剪纸', '现代几何']
const sizes = [
  { label: '手机竖屏 · 9:16', value: '9:16' },
  { label: '桌面横屏 · 16:9', value: '16:9' },
  { label: '平板 · 4:3', value: '4:3' },
]
const qualities = [
  { label: '快速预览 · SD-Turbo 4 步', value: 'preview' },
  { label: '精细成品 · SD-Turbo 8 步', value: 'fine' },
]
const colors = [
  { name: '朱砂', hex: '#9E4B3B' },
  { name: '黛蓝', hex: '#2E4A4A' },
  { name: '浅金', hex: '#C9A85C' },
  { name: '月白', hex: '#E8EDEC' },
  { name: '青绿', hex: '#7E8C6B' },
  { name: '赭石', hex: '#8C6239' },
]

const activeMode = ref('basic')
const motif = ref('花卉纹')
const style = ref('新中式')
const size = ref('9:16')
const quality = ref('fine')
const selectedColors = ref([colors[0], colors[2]])
const generating = ref(false)
const notice = ref('')
const result = ref(null)
const activeTask = ref(null)
const statusText = ref('')
const tiles = ref([])
const selectedTileId = ref(null)
const tilesLoading = ref(true)
const productInput = ref(null)
const surfaceEditor = ref(null)
const productFile = ref(null)
const productPreview = ref('')
const productCorners = ref([
  [0.2, 0.24],
  [0.8, 0.24],
  [0.8, 0.78],
  [0.2, 0.78],
])
const surfaceAdjusting = ref(false)
const draggingCorner = ref(-1)
let cancelled = false

const selectedTile = computed(() => {
  return tiles.value.find((item) => item.id === selectedTileId.value) || null
})

const visibleTiles = computed(() => {
  return tiles.value.filter((item) => item.motif === motif.value)
})

const displayReference = computed(() => {
  return selectedTile.value ? apiAsset(selectedTile.value.image) : ''
})

function selectTileForMotif() {
  const pool = tiles.value.filter((item) => item.motif === motif.value)
  selectedTileId.value = pool[0]?.id || null
}

async function loadTiles() {
  tilesLoading.value = true
  try {
    const data = await apiFetch('/api/tiles?limit=100')
    tiles.value = data.items || []
    selectTileForMotif()
  } catch (error) {
    tiles.value = []
    notify(`预置纹样库加载失败：${error.message}`, 'error')
  } finally {
    tilesLoading.value = false
  }
}

function sleep(ms) {
  return new Promise((resolve) => window.setTimeout(resolve, ms))
}

function toggleColor(color) {
  const exists = selectedColors.value.some((item) => item.hex === color.hex)
  if (exists) {
    selectedColors.value = selectedColors.value.filter((item) => item.hex !== color.hex)
  } else if (selectedColors.value.length < 3) {
    selectedColors.value = [...selectedColors.value, color]
  } else {
    notify('最多选择三种主色', 'info')
  }
}

const compositionLabels = {
  center: '中心对称',
  stripe: '二方连续',
  grid: '四方连续',
}

function compositionLabel(value) {
  return compositionLabels[value] || value || '中心对称'
}

watch(motif, selectTileForMotif)
onMounted(loadTiles)

function pickProduct() {
  productInput.value?.click()
}

function defaultProductCorners() {
  return [
    [0.2, 0.24],
    [0.8, 0.24],
    [0.8, 0.78],
    [0.2, 0.78],
  ]
}

function detectProductSurface(url) {
  return new Promise((resolve) => {
    const image = new Image()
    image.onload = () => {
      try {
        const maxSide = 260
        const scale = Math.min(1, maxSide / Math.max(image.naturalWidth, image.naturalHeight))
        const width = Math.max(1, Math.round(image.naturalWidth * scale))
        const height = Math.max(1, Math.round(image.naturalHeight * scale))
        const canvas = document.createElement('canvas')
        canvas.width = width
        canvas.height = height
        const context = canvas.getContext('2d', { willReadFrequently: true })
        context.drawImage(image, 0, 0, width, height)
        const { data } = context.getImageData(0, 0, width, height)
        const border = []
        for (let x = 0; x < width; x += 2) {
          for (const y of [0, 1, height - 2, height - 1]) {
            const index = (y * width + x) * 4
            border.push([data[index], data[index + 1], data[index + 2]])
          }
        }
        const background = [0, 1, 2].map((channel) => {
          const values = border.map((item) => item[channel]).sort((a, b) => a - b)
          return values[Math.floor(values.length / 2)] || 240
        })
        const rows = new Array(height).fill(0)
        const cols = new Array(width).fill(0)
        for (let y = 0; y < height; y += 1) {
          for (let x = 0; x < width; x += 1) {
            const index = (y * width + x) * 4
            const distance =
              Math.abs(data[index] - background[0]) +
              Math.abs(data[index + 1] - background[1]) +
              Math.abs(data[index + 2] - background[2])
            if (distance > 78) {
              rows[y] += 1
              cols[x] += 1
            }
          }
        }
        const maxRow = Math.max(...rows)
        const maxCol = Math.max(...cols)
        if (maxRow < width * 0.12 || maxCol < height * 0.12) {
          resolve(defaultProductCorners())
          return
        }
        const rowLimit = maxRow * 0.68
        const colLimit = maxCol * 0.55
        const rowIndexes = rows.map((count, index) => (count >= rowLimit ? index : -1)).filter((index) => index >= 0)
        const colIndexes = cols.map((count, index) => (count >= colLimit ? index : -1)).filter((index) => index >= 0)
        if (!rowIndexes.length || !colIndexes.length) {
          resolve(defaultProductCorners())
          return
        }
        const top = Math.max(0, rowIndexes[0] / height)
        const bottom = Math.min(1, (rowIndexes[rowIndexes.length - 1] + 1) / height)
        const left = Math.max(0, colIndexes[0] / width)
        const right = Math.min(1, (colIndexes[colIndexes.length - 1] + 1) / width)
        if (right - left < 0.15 || bottom - top < 0.12) {
          resolve(defaultProductCorners())
          return
        }
        resolve([
          [left + 0.01, top + 0.01],
          [right - 0.01, top + 0.01],
          [right - 0.01, bottom - 0.01],
          [left + 0.01, bottom - 0.01],
        ])
      } catch {
        resolve(defaultProductCorners())
      }
    }
    image.onerror = () => resolve(defaultProductCorners())
    image.src = url
  })
}

async function onProductPicked(event) {
  const file = event.target.files?.[0]
  event.target.value = ''
  if (!file) return
  if (!file.type.startsWith('image/')) {
    notify('请选择图片文件', 'error')
    return
  }
  if (file.size > 12 * 1024 * 1024) {
    notify('产品图片不能超过 12MB', 'error')
    return
  }
  if (productPreview.value) URL.revokeObjectURL(productPreview.value)
  productFile.value = file
  productPreview.value = URL.createObjectURL(file)
  productCorners.value = defaultProductCorners()
  surfaceAdjusting.value = false
  result.value = null
  const token = ++previewToken
  const detected = await detectProductSurface(productPreview.value)
  if (token === previewToken && productFile.value === file) {
    productCorners.value = detected
  }
}

function moveCorner(event) {
  if (draggingCorner.value < 0 || !surfaceEditor.value) return
  const rect = surfaceEditor.value.getBoundingClientRect()
  const x = Math.min(1, Math.max(0, (event.clientX - rect.left) / rect.width))
  const y = Math.min(1, Math.max(0, (event.clientY - rect.top) / rect.height))
  const next = productCorners.value.map((point) => [...point])
  next[draggingCorner.value] = [x, y]
  productCorners.value = next
}

function stopCornerDrag() {
  draggingCorner.value = -1
  window.removeEventListener('pointermove', moveCorner)
  window.removeEventListener('pointerup', stopCornerDrag)
}

function startCornerDrag(index, event) {
  event.preventDefault()
  draggingCorner.value = index
  window.addEventListener('pointermove', moveCorner)
  window.addEventListener('pointerup', stopCornerDrag, { once: true })
}

async function uploadProductPhoto() {
  if (!productFile.value) throw new Error('请先上传产品照片')
  const form = new FormData()
  form.append('file', productFile.value)
  statusText.value = '正在上传产品照片…'
  const uploaded = await apiFetch('/api/generations/product-upload', {
    method: 'POST',
    body: form,
  })
  return uploaded.filename
}

async function generate() {
  if (generating.value) return
  generating.value = true
  cancelled = false
  notice.value = ''
  result.value = null
  activeTask.value = null
  statusText.value = '正在提交生成任务…'
  try {
    let productAsset = null
    if (activeMode.value === 'product') {
      if (!productFile.value) {
        notice.value = '产品应用需要先上传一张产品照片，再框出要印纹样的平面。'
        notify('请先上传产品照片', 'info')
        return
      }
      productAsset = await uploadProductPhoto()
      statusText.value = '正在提交生成任务…'
    }
    if (!selectedTile.value) {
      notice.value = '预置纹样库暂时没有可用的纹样切片，请先在管理端添加。'
      notify('请选择预置纹样', 'info')
      return
    }
    statusText.value = '正在提交生成任务…'
    const created = await apiFetch('/api/generations', {
      method: 'POST',
      body: JSON.stringify({
        mode: activeMode.value,
        motif: motif.value,
        style: style.value,
        size: activeMode.value === 'wallpaper' ? size.value : '1:1',
        quality: quality.value,
        colors: selectedColors.value.map((item) => item.hex),
        product_asset: productAsset,
        product_corners: activeMode.value === 'product' ? productCorners.value : null,
        tile_id: selectedTile.value.id,
      }),
    })
    activeTask.value = created
    statusText.value = '任务已排队'
    let task = created
    for (let attempt = 0; attempt < 120; attempt += 1) {
      if (cancelled) return
      if (attempt > 0) await sleep(700)
      task = await apiFetch(`/api/generations/${created.id}`)
      activeTask.value = task
      if (task.status === 'done') {
        result.value = { ...task, image: apiAsset(task.image) }
        statusText.value = '生成完成'
        notify('纹样生成完成', 'success')
        break
      }
      if (task.status === 'failed') {
        throw new Error(task.error || '生成失败')
      }
      statusText.value = task.status === 'running' ? '正在生成纹样…' : '排队等待生成…'
    }
    if (!result.value) throw new Error('生成超时，请稍后重试')
  } catch (error) {
    notice.value = `生成失败：${error.message}`
    statusText.value = '生成失败'
    notify('纹样生成失败', 'error')
  } finally {
    generating.value = false
  }
}

onBeforeUnmount(() => {
  cancelled = true
  stopCornerDrag()
  if (productPreview.value) URL.revokeObjectURL(productPreview.value)
})
</script>

<template>
  <div class="page create-page">
    <div class="container">
      <header class="page-head">
        <div>
          <p class="page-kicker">MAKING / 创作台</p>
          <h1 class="page-title">纹样创作</h1>
        </div>
        <p class="page-subtitle">
          先选一条纹样谱系，再决定构成与颜色。右侧的馆藏参考来自真实记录，生成由本地纹样算法管线完成。
        </p>
      </header>

      <div class="mode-tabs">
        <button
          v-for="mode in modes"
          :key="mode.id"
          class="mode-tab"
          :class="{ 'is-active': activeMode === mode.id }"
          @click="activeMode = mode.id"
        >
          <span class="mode-tab__no">{{ mode.no }}</span>
          <span class="mode-tab__label">{{ mode.label }}</span>
          <small>{{ mode.note }}</small>
        </button>
      </div>

      <div class="create-layout">
        <section class="create-form paper-panel">
          <div class="form-heading">
            <p class="eyebrow">PARAMETERS / 参数</p>
            <h2>{{ modes.find((mode) => mode.id === activeMode)?.description }}</h2>
          </div>

          <div v-if="activeMode === 'product'" class="form-section">
            <span class="field-label">01 / 产品照片 <small>系统自动识别可印面</small></span>
            <input
              ref="productInput"
              type="file"
              accept="image/*"
              class="product-file-input"
              @change="onProductPicked"
            />
            <div class="product-upload-row">
              <button type="button" class="btn btn--ghost" @click="pickProduct">
                <AppIcon name="upload" :size="16" />
                {{ productFile ? '重新上传' : '上传产品照片' }}
              </button>
              <span v-if="productFile" class="product-file-name">{{ productFile.name }}</span>
            </div>
            <div v-if="productPreview" ref="surfaceEditor" class="product-surface">
              <img :src="productPreview" alt="上传的产品照片" draggable="false" />
              <svg class="surface-polygon" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
                <polygon :points="cornerPoints" />
              </svg>
              <button
                v-for="(point, index) in productCorners"
                v-show="surfaceAdjusting"
                :key="index"
                type="button"
                class="surface-handle"
                :style="{ left: `${point[0] * 100}%`, top: `${point[1] * 100}%` }"
                :aria-label="`产品范围角点 ${index + 1}`"
                @pointerdown="startCornerDrag(index, $event)"
              ></button>
            </div>
            <div v-if="productPreview" class="product-adjust-row">
              <button type="button" class="text-link" @click="surfaceAdjusting = !surfaceAdjusting">
                {{ surfaceAdjusting ? '收起微调' : '微调贴合范围' }}
              </button>
              <p class="product-hint">
                {{ surfaceAdjusting ? '拖动四个圆点，微调产品上要印纹样的区域。' : '系统已自动识别产品可印面；需要时可点“微调贴合范围”。' }}
              </p>
            </div>
          </div>

          <div class="form-section">
            <span class="field-label">{{ activeMode === 'product' ? '02' : '01' }} / 纹样主题</span>
            <div class="chip-row">
              <button
                v-for="item in motifIndex"
                :key="item.label"
                class="chip"
                :class="{ 'is-active': motif === item.label }"
                @click="motif = item.label"
              >
                {{ item.label }}
              </button>
            </div>
          </div>

          <div class="form-section">
            <span class="field-label">预置纹样库 <small>手工裁切、已入库</small></span>
            <p v-if="tilesLoading" class="library-note">正在加载纹样切片…</p>
            <div v-else-if="visibleTiles.length" class="tile-library-grid">
              <button
                v-for="tile in visibleTiles"
                :key="tile.id"
                type="button"
                class="tile-card"
                :class="{ 'is-active': selectedTile?.id === tile.id }"
                @click="selectedTileId = tile.id"
              >
                <img :src="apiAsset(tile.image)" :alt="tile.name" />
                <span>{{ tile.name }}</span>
              </button>
            </div>
            <p v-else class="library-note">这个主题还没有预置切片，请先在管理端添加。</p>
            <p class="library-note">创作只从预置库中选一块纹样，再交给本地 SD-Turbo 生成变体。</p>
          </div>

          <div class="form-section" v-if="activeMode !== 'basic'">
            <span class="field-label">{{ activeMode === 'product' ? '03' : '02' }} / 风格</span>
            <select v-model="style" class="field-select">
              <option v-for="item in styles" :key="item">{{ item }}</option>
            </select>
          </div>

          <div class="form-section" v-if="activeMode === 'wallpaper'">
            <span class="field-label">03 / 画面尺寸</span>
            <select v-model="size" class="field-select">
              <option v-for="item in sizes" :key="item.value" :value="item.value">{{ item.label }}</option>
            </select>
          </div>

          <div class="form-section">
            <span class="field-label">{{ activeMode === 'wallpaper' ? '04' : activeMode === 'product' ? '04' : '02' }} / 生成质量</span>
            <select v-model="quality" class="field-select">
              <option v-for="item in qualities" :key="item.value" :value="item.value">{{ item.label }}</option>
            </select>
          </div>

          <div class="form-section">
            <span class="field-label">
              {{ activeMode === 'basic' ? '03' : activeMode === 'product' ? '05' : '05' }} / 主色
              <small>最多三种</small>
            </span>
            <div class="color-row">
              <button
                v-for="color in colors"
                :key="color.hex"
                class="color-option"
                :class="{ 'is-active': selectedColors.some((item) => item.hex === color.hex) }"
                :title="`${color.name} ${color.hex}`"
                @click="toggleColor(color)"
              >
                <span :style="{ background: color.hex }"></span>
                {{ color.name }}
              </button>
            </div>
          </div>

          <div class="form-section form-section--bottom">
            <div class="submit-line">
              <button class="btn btn--primary" :disabled="generating" @click="generate">
                <AppIcon name="arrow" :size="16" />
                {{ generating ? '生成中…' : '开始生成' }}
              </button>
              <span class="submit-note">
                {{ generating ? statusText : quality === 'preview' ? '快速预览' : '精细成品' }}
              </span>
            </div>
            <p v-if="notice" class="form-notice">{{ notice }}</p>
          </div>
        </section>

        <aside class="reference-panel">
          <div class="reference-heading">
            <p class="eyebrow">REFERENCE / 预置纹样</p>
            <span class="catalogue-no">{{ selectedTile ? `TILE #${selectedTile.id}` : 'NO TILE' }}</span>
          </div>
          <div class="reference-image">
            <img :src="displayReference" :alt="selectedTile?.name || '预置纹样'" />
            <span class="reference-image__note">预置库切片</span>
          </div>
          <div class="reference-meta">
            <h2>{{ selectedTile?.name || '暂无可用纹样' }}</h2>
            <p v-if="selectedTile">{{ selectedTile.motif }} · {{ selectedTile.dynasty }} · {{ selectedTile.carrier }}</p>
            <p v-if="selectedTile?.sourcePatternId" class="tile-source">来源馆藏：{{ selectedTile.sourcePatternId }}</p>
          </div>
          <p class="auto-reference-note">
            你选择的切片会作为 SD-Turbo 的 img2img 种子，生成同风格变体；创作不再临时裁图。
          </p>
        </aside>
      </div>

      <section v-if="result" class="result-section">
        <div class="section-head">
          <div>
            <p class="eyebrow">OUTPUT / 生成结果</p>
            <h2 class="section-title">这次生成</h2>
          </div>
          <span class="catalogue-no">TASK #{{ result.id }}</span>
        </div>
        <div class="result-grid">
          <img :src="result.image" alt="生成结果" />
          <div class="result-meta">
            <p class="result-prompt">{{ result.prompt }}</p>
            <dl class="result-facts">
              <div><dt>模式</dt><dd>{{ modes.find((mode) => mode.id === result.mode)?.label }}</dd></div>
              <div><dt>生成模型</dt><dd>{{ result.selfCheck?.diffusion?.provider === 'tiny-sd' ? 'Tiny-SD · 本地' : result.selfCheck?.diffusion?.provider === 'sd-turbo' ? 'SD-Turbo · 本地' : '程序化兜底' }}</dd></div>
              <div><dt>扩散步数</dt><dd>{{ result.selfCheck?.diffusion?.steps || 0 }} 步</dd></div>
              <div><dt>img2img 强度</dt><dd>{{ result.selfCheck?.diffusion?.strength || 0 }}</dd></div>
              <div><dt>构图</dt><dd>{{ compositionLabel(result.params?.composition) }}</dd></div>
              <div><dt>结构条件</dt><dd>{{ result.params?.control }}</dd></div>
              <div><dt>结构自检</dt><dd>{{ Math.round((result.selfCheck?.final?.score || 0) * 100) }} / 100</dd></div>
              <div><dt>重试次数</dt><dd>{{ Math.max(0, (result.selfCheck?.attempts?.length || 1) - 1) }}</dd></div>
            </dl>
            <p class="result-check" :class="{ 'is-warning': !result.selfCheck?.final?.passed }">
              {{ result.selfCheck?.final?.passed ? '结构自检通过：对称性、覆盖率和主色匹配在阈值内。' : '结构自检未完全通过，可换一组主色或构图重试。' }}
            </p>
            <a :href="result.image" download class="btn btn--primary">
              <AppIcon name="arrow" :size="16" /> 下载 PNG
            </a>
          </div>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.create-page {
  padding-top: 44px;
}

.mode-tabs {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  border-top: 1px solid var(--line);
  border-bottom: 1px solid var(--line);
}

.mode-tab {
  display: grid;
  grid-template-columns: 32px 1fr;
  grid-template-rows: auto auto;
  gap: 2px 8px;
  padding: 17px 18px;
  border: 0;
  border-right: 1px solid var(--line-soft);
  background: transparent;
  text-align: left;
  transition: background 0.3s var(--ease), padding-left 0.3s var(--ease);
}

.mode-tab:last-child {
  border-right: 0;
}

.mode-tab:hover,
.mode-tab.is-active {
  padding-left: 23px;
  background: rgba(49, 87, 97, 0.12);
  box-shadow: inset 0 4px 0 var(--terracotta);
}

.mode-tab__no {
  grid-row: span 2;
  padding-top: 4px;
  color: var(--ink-mute);
  font-size: 18px;
  letter-spacing: 0.12em;
}

.mode-tab__label {
  font-family: var(--serif);
  font-size: 21px;
  font-weight: 500;
}

.mode-tab small {
  color: var(--ink-mute);
  font-size: 18px;
}

.create-layout {
  display: grid;
  grid-template-columns: minmax(0, 1.05fr) minmax(300px, 0.72fr);
  gap: 52px;
  align-items: start;
  padding-top: 34px;
}

.create-form {
  padding: 28px 30px 24px;
  border-top: 4px solid var(--moss-deep);
}

.form-heading {
  padding-bottom: 17px;
  border-bottom: 1px solid var(--line);
}

.form-heading h2 {
  max-width: 480px;
  margin-top: 8px;
  font-family: var(--serif);
  font-size: 22px;
  font-weight: 500;
  line-height: 1.6;
}

.form-section {
  padding: 21px 0;
  border-bottom: 1px solid var(--line-soft);
}

.form-section .field-label small {
  margin-left: 9px;
  color: var(--ink-mute);
  font-size: 18px;
}

.product-file-input {
  display: none;
}

.product-upload-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
  margin-top: 12px;
}

.product-file-name {
  overflow: hidden;
  max-width: 260px;
  color: var(--ink-mute);
  font-size: 18px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.product-surface {
  position: relative;
  overflow: hidden;
  margin-top: 14px;
  border: 1px solid var(--line);
  background: var(--paper-deep);
  line-height: 0;
}

.product-surface img {
  display: block;
  width: 100%;
  height: auto;
  user-select: none;
}

.surface-polygon {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  pointer-events: none;
}

.surface-polygon polygon {
  fill: rgba(49, 87, 97, 0.14);
  stroke: rgba(248, 245, 236, 0.95);
  stroke-width: 1;
  stroke-dasharray: 4 3;
  vector-effect: non-scaling-stroke;
}

.surface-handle {
  position: absolute;
  width: 20px;
  height: 20px;
  padding: 0;
  transform: translate(-50%, -50%);
  border: 2px solid var(--paper-soft);
  border-radius: 50%;
  background: var(--terracotta);
  box-shadow: 0 2px 8px rgba(23, 34, 38, 0.3);
  cursor: grab;
  touch-action: none;
}

.surface-handle:active {
  cursor: grabbing;
}

.product-adjust-row {
  display: flex;
  align-items: flex-start;
  gap: 14px;
  margin-top: 10px;
}

.product-adjust-row .text-link {
  flex: 0 0 auto;
  margin-top: 0;
  padding: 0;
  border: 0;
  border-bottom: 1px solid currentColor;
  background: transparent;
  color: var(--moss-deep);
  font-size: 18px;
}

.product-hint {
  margin-top: 0;
  color: var(--ink-mute);
  font-size: 18px;
  line-height: 1.7;
}

.pattern-source-tabs {
  display: flex;
  gap: 8px;
  margin-top: 12px;
}

.tile-library-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
  margin-top: 12px;
}

.tile-card {
  overflow: hidden;
  padding: 0;
  border: 2px solid transparent;
  border-radius: 2px;
  background: var(--paper-deep);
  text-align: left;
}

.tile-card img {
  display: block;
  width: 100%;
  aspect-ratio: 1;
  object-fit: cover;
}

.tile-card span {
  display: block;
  overflow: hidden;
  padding: 6px 7px 7px;
  color: var(--ink-soft);
  font-size: 18px;
  line-height: 1.35;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.tile-card.is-active {
  border-color: var(--terracotta);
}

.library-note {
  margin-top: 10px;
  color: var(--ink-mute);
  font-size: 18px;
  line-height: 1.65;
}

.tile-source {
  margin-top: 10px;
  color: var(--ink-mute);
  font-size: 18px;
}

.pattern-source-tabs button {
  padding: 7px 13px;
  border: 1px solid var(--line);
  border-radius: 2px;
  background: transparent;
  color: var(--ink-soft);
  font-size: 18px;
}

.pattern-source-tabs button.is-active {
  border-color: var(--moss-deep);
  background: rgba(49, 87, 97, 0.12);
  color: var(--ink);
}

.pattern-crop-surface {
  position: relative;
  overflow: hidden;
  margin-top: 14px;
  border: 1px solid var(--line);
  background: var(--paper-deep);
  cursor: crosshair;
  touch-action: none;
  user-select: none;
}

.pattern-crop-surface img {
  display: block;
  width: 100%;
  height: auto;
  pointer-events: none;
}

.pattern-crop-box {
  position: absolute;
  border: 2px solid var(--paper-soft);
  box-shadow: 0 0 0 9999px rgba(24, 35, 38, 0.48);
  pointer-events: none;
}

.pattern-crop-preview {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-top: 12px;
  color: var(--ink-mute);
  font-size: 18px;
}

.pattern-crop-preview img {
  width: 76px;
  height: 76px;
  border: 1px solid var(--line);
  background: var(--paper-deep);
  object-fit: cover;
}

.auto-reference-note--inline {
  margin-top: 12px;
  padding-top: 0;
  border-top: 0;
}

.form-section .chip-row {
  margin-top: 12px;
}

.color-row {
  display: flex;
  flex-wrap: wrap;
  gap: 10px 15px;
  margin-top: 12px;
}

.color-option {
  display: flex;
  align-items: center;
  gap: 6px;
  border: 0;
  background: transparent;
  color: var(--ink-soft);
  font-size: 18px;
}

.color-option span {
  width: 21px;
  height: 21px;
  border: 2px solid transparent;
  border-radius: 50%;
  outline: 1px solid var(--line);
}

.color-option.is-active span {
  border-color: var(--paper-soft);
  outline: 2px solid var(--terracotta);
}

.form-section--bottom {
  border-bottom: 0;
}

.submit-line {
  display: flex;
  align-items: center;
  gap: 14px;
}

.submit-note {
  color: var(--ink-mute);
  font-size: 18px;
}

.form-notice {
  max-width: 600px;
  margin-top: 15px;
  padding-left: 12px;
  border-left: 2px solid var(--ochre);
  color: var(--ink-soft);
  font-size: 18px;
  line-height: 1.7;
}

.reference-panel {
  position: sticky;
  top: 104px;
  padding-top: 16px;
  border-top: 4px solid var(--terracotta);
}

.reference-heading {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  padding-bottom: 11px;
  border-bottom: 1px solid var(--line);
}

.reference-image {
  position: relative;
  overflow: hidden;
  margin-top: 14px;
  border: 2px solid var(--moss-deep);
  border-radius: var(--radius);
  background: var(--paper-deep);
}

.reference-image__note {
  position: absolute;
  right: 10px;
  bottom: 10px;
  padding: 4px 9px;
  border-radius: 2px;
  background: rgba(25, 54, 63, 0.84);
  color: var(--paper-soft);
  font-size: 18px;
  letter-spacing: 0.04em;
}

.reference-image img {
  width: 100%;
  aspect-ratio: 4 / 5;
  object-fit: contain;
  padding: 10px;
  background: var(--paper-soft);
}

.reference-meta {
  padding-top: 15px;
}

.auto-reference-note {
  margin-top: 18px;
  padding-top: 13px;
  border-top: 1px solid var(--line);
  color: var(--ink-mute);
  font-size: 18px;
  line-height: 1.7;
}

.reference-meta h2 {
  font-family: var(--serif);
  font-size: 24px;
  font-weight: 500;
  line-height: 1.45;
}

.reference-meta p {
  margin: 4px 0 13px;
  color: var(--ink-mute);
  font-size: 18px;
}

.reference-meta .text-link {
  margin-top: 17px;
}

.result-section {
  padding-top: 68px;
}

.result-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.2fr) minmax(280px, 0.8fr);
  gap: 32px;
  align-items: start;
  margin-top: 16px;
}

.result-grid > img {
  width: 100%;
  max-width: 760px;
  border: 1px solid var(--line);
  border-radius: var(--radius);
  background-color: var(--paper-soft);
  background-image: linear-gradient(45deg, rgba(49, 87, 97, 0.08) 25%, transparent 25%),
    linear-gradient(-45deg, rgba(49, 87, 97, 0.08) 25%, transparent 25%),
    linear-gradient(45deg, transparent 75%, rgba(49, 87, 97, 0.08) 75%),
    linear-gradient(-45deg, transparent 75%, rgba(49, 87, 97, 0.08) 75%);
  background-position: 0 0, 0 12px, 12px -12px, -12px 0;
  background-size: 24px 24px;
}

.result-meta {
  display: grid;
  gap: 16px;
  padding-top: 4px;
}

.result-prompt {
  color: var(--ink-soft);
  font-size: 18px;
  line-height: 1.8;
}

.result-facts {
  display: grid;
  gap: 0;
  margin: 0;
  border-top: 1px solid var(--line);
}

.result-facts div {
  display: grid;
  grid-template-columns: 92px minmax(0, 1fr);
  gap: 12px;
  padding: 10px 0;
  border-bottom: 1px solid var(--line-soft);
}

.result-facts dt {
  color: var(--ink-mute);
  font-size: 18px;
}

.result-facts dd {
  margin: 0;
  color: var(--ink);
  font-size: 18px;
}

.result-check {
  padding-left: 12px;
  border-left: 2px solid var(--moss);
  color: var(--ink-soft);
  font-size: 18px;
  line-height: 1.7;
}

.result-check.is-warning {
  border-left-color: var(--ochre);
}

@media (max-width: 860px) {
  .result-grid {
    grid-template-columns: 1fr;
    gap: 20px;
  }
}

@media (max-width: 940px) {
  .create-layout {
    grid-template-columns: 1fr;
    gap: 32px;
  }

  .reference-panel {
    position: static;
    max-width: 460px;
  }
}

@media (max-width: 650px) {
  .mode-tabs {
    grid-template-columns: 1fr;
  }

  .mode-tab {
    border-right: 0;
    border-bottom: 1px solid var(--line-soft);
  }

  .mode-tab:last-child {
    border-bottom: 0;
  }

  .create-form {
    padding: 22px 19px;
  }
}
</style>
