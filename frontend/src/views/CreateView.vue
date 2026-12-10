<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import AppIcon from '../components/AppIcon.vue'
import { apiAsset, apiFetch } from '../lib/api'
import { useAuth } from '../lib/auth'
import { motifIndex, patterns } from '../data/patterns'
import { notify } from '../lib/toast'

const modes = [
  { id: 'basic', no: '01', label: '基础纹样', note: '纯色底 / 透明底' },
  { id: 'wallpaper', no: '02', label: '壁纸创作', note: '手机 / 桌面 / 平板' },
  { id: 'product', no: '03', label: '产品应用', note: '上传产品 / 四角贴合' },
]

const modeHints = {
  basic: '程序化底稿定构成，再交给扩散模型出变体。',
  wallpaper: '按所选比例生成完整画面，可直接做屏保。',
  product: '上传产品照片，框出可印面后按透视贴合。',
}

const styles = ['新中式', '水墨', '青花', '鎏金', '剪纸', '现代几何']
const sizes = [
  { label: '方形 · 1:1', value: '1:1', modes: ['basic', 'wallpaper', 'product'] },
  { label: '竖版 · 3:4', value: '3:4', modes: ['basic', 'product'] },
  { label: '手机 · 9:16', value: '9:16', modes: ['basic', 'wallpaper'] },
  { label: '桌面 · 16:9', value: '16:9', modes: ['wallpaper'] },
  { label: '平板 · 4:3', value: '4:3', modes: ['wallpaper'] },
]
const qualities = [
  { label: '快速预览 · 4 步', value: 'preview' },
  { label: '精细成品 · 8 步', value: 'fine' },
]
const colors = [
  { name: '朱砂', hex: '#9E4B3B' },
  { name: '黛蓝', hex: '#2E4A4A' },
  { name: '浅金', hex: '#C9A85C' },
  { name: '月白', hex: '#E8EDEC' },
  { name: '青绿', hex: '#7E8C6B' },
  { name: '赭石', hex: '#8C6239' },
]

const { isAuthenticated } = useAuth()

const activeMode = ref('basic')
const motif = ref('花卉纹')
const style = ref('新中式')
const size = ref('1:1')
const quality = ref('fine')
const selectedColors = ref([colors[0], colors[2]])
const generating = ref(false)
const notice = ref('')
const result = ref(null)
const statusText = ref('')
const productInput = ref(null)
const surfaceEditor = ref(null)
const productFile = ref(null)
const productPreview = ref('')
const productAspect = ref(1)
const productCorners = ref([
  [0.2, 0.24],
  [0.8, 0.24],
  [0.8, 0.78],
  [0.2, 0.78],
])
const surfaceAdjusting = ref(false)
const draggingCorner = ref(-1)
let cancelled = false
let previewToken = 0

const availableSizes = computed(() => sizes.filter((item) => item.modes.includes(activeMode.value)))

const activeModeMeta = computed(() => modes.find((mode) => mode.id === activeMode.value))

const modelNote =
  '先由程序化算法画出底稿，再交给本地 SD-Turbo 或多模态模型出变体；模型不可用时回退程序化纹理。'

const stepPlan = computed(() => {
  const list = ['motif']
  if (activeMode.value !== 'basic') list.push('style')
  list.push('size', 'quality', 'colors')
  return list
})

function stepOf(key) {
  const index = stepPlan.value.indexOf(key)
  return String(index < 0 ? 1 : index + 1).padStart(2, '0')
}

const sizeRatio = computed(() => {
  const [w, h] = String(size.value).split(':').map(Number)
  const ratio = w && h ? w / h : 1
  return { value: ratio, maxWidth: `min(100%, ${Math.round(300 * ratio)}px)` }
})

const cornerPoints = computed(() =>
  productCorners.value.map((point) => `${point[0] * 100},${point[1] * 100}`).join(' '),
)

const productFrameStyle = computed(() => ({
  width: `min(100%, ${Math.round(300 * Math.max(0.35, Math.min(3, productAspect.value)))}px)`,
  aspectRatio: String(productAspect.value),
}))

// 只取同类馆藏做气质参考：小尺寸条带，不复刻具体纹样
const references = computed(() =>
  patterns.filter((item) => item.motifType === motif.value).slice(0, 4),
)

const stageState = computed(() => {
  if (generating.value) return 'loading'
  return result.value ? 'result' : 'idle'
})

const resultFrameStyle = computed(() => {
  const [w, h] = String(result.value?.size || size.value).split(':').map(Number)
  const ratio = w && h ? w / h : 1
  return { aspectRatio: ratio, maxWidth: `min(100%, 330px, calc(40vh * ${ratio}))` }
})

watch(activeMode, () => {
  if (!availableSizes.value.some((item) => item.value === size.value)) {
    size.value = availableSizes.value[0]?.value || '1:1'
  }
})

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

function providerLabel(provider) {
  const table = {
    kolors: 'Kwai-Kolors · 生成',
    flux: 'FLUX.1 · 生成',
    'deepseek-multimodal': 'DeepSeek 多模态',
    'tiny-sd': 'Tiny-SD · 本地',
    'sd-turbo': 'SD-Turbo · 本地',
  }
  return table[provider] || '程序化兜底'
}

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
  const previewImage = new Image()
  previewImage.onload = () => {
    if (previewImage.naturalWidth && previewImage.naturalHeight) {
      productAspect.value = previewImage.naturalWidth / previewImage.naturalHeight
    }
  }
  previewImage.src = productPreview.value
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
  if (!isAuthenticated.value) {
    notice.value = '生成结果会存进你的创作记录，请先登录。'
    notify('请先登录再生成', 'info')
    return
  }
  generating.value = true
  cancelled = false
  notice.value = ''
  result.value = null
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
    const created = await apiFetch('/api/generations', {
      method: 'POST',
      body: JSON.stringify({
        mode: activeMode.value,
        motif: motif.value,
        style: style.value,
        size: size.value,
        quality: quality.value,
        colors: selectedColors.value.map((item) => item.hex),
        product_asset: productAsset,
        product_corners: activeMode.value === 'product' ? productCorners.value : null,
      }),
    })
    statusText.value = '任务已排队'
    let task = created
    for (let attempt = 0; attempt < 180; attempt += 1) {
      if (cancelled) return
      if (attempt > 0) await sleep(700)
      task = await apiFetch(`/api/generations/${created.id}`)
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
          选主题、格式和主色，直接生成本地纹样；三类结果都会写进你的创作记录。
        </p>
      </header>

      <div class="workbench">
        <!-- 01 选项栏 -->
        <aside class="col col--params">
          <p class="col-head">
            <span class="eyebrow">OPTIONS / 选项栏</span>
            <span class="col-head__no">{{ activeModeMeta?.no }}</span>
          </p>

          <div class="mode-switch" role="tablist" aria-label="创作模式">
            <button
              v-for="mode in modes"
              :key="mode.id"
              type="button"
              role="tab"
              class="mode-switch__item"
              :class="{ 'is-active': activeMode === mode.id }"
              :aria-selected="activeMode === mode.id"
              @click="activeMode = mode.id"
            >
              <span class="mode-switch__no">{{ mode.no }}</span>
              <span class="mode-switch__label">{{ mode.label }}</span>
              <small>{{ mode.note }}</small>
            </button>
          </div>
          <p class="mode-hint">{{ modeHints[activeMode] }}</p>

          <div class="param">
            <span class="field-label">{{ stepOf('motif') }} / 纹样主题</span>
            <div class="chip-row">
              <button
                v-for="item in motifIndex"
                :key="item.label"
                type="button"
                class="chip"
                :class="{ 'is-active': motif === item.label }"
                @click="motif = item.label"
              >
                {{ item.label }}
              </button>
            </div>
          </div>

          <div v-if="activeMode !== 'basic'" class="param param--inline">
            <span class="field-label">{{ stepOf('style') }} / 风格</span>
            <select v-model="style" class="field-select" aria-label="风格">
              <option v-for="item in styles" :key="item">{{ item }}</option>
            </select>
          </div>

          <div class="param param--inline">
            <span class="field-label">{{ stepOf('size') }} / 格式</span>
            <select v-model="size" class="field-select" aria-label="输出格式">
              <option v-for="item in availableSizes" :key="item.value" :value="item.value">
                {{ item.label }}
              </option>
            </select>
          </div>

          <div class="param param--inline">
            <span class="field-label">{{ stepOf('quality') }} / 质量</span>
            <select v-model="quality" class="field-select" aria-label="生成质量">
              <option v-for="item in qualities" :key="item.value" :value="item.value">
                {{ item.label }}
              </option>
            </select>
          </div>

          <div class="param">
            <span class="field-label">
              {{ stepOf('colors') }} / 主色
              <small>最多三种</small>
            </span>
            <div class="color-row">
              <button
                v-for="color in colors"
                :key="color.hex"
                type="button"
                class="color-option"
                :class="{ 'is-active': selectedColors.some((item) => item.hex === color.hex) }"
                :title="`${color.name} ${color.hex}`"
                :aria-pressed="selectedColors.some((item) => item.hex === color.hex)"
                @click="toggleColor(color)"
              >
                <span :style="{ background: color.hex }"></span>
                {{ color.name }}
              </button>
            </div>
          </div>

          <div class="param-foot">
            <p v-if="notice" class="form-notice">{{ notice }}</p>
            <p class="foot-note">{{ modelNote }}</p>
            <button class="btn btn--primary submit" :disabled="generating" @click="generate">
              <AppIcon name="arrow" :size="16" />
              {{ generating ? '生成中…' : '开始生成' }}
            </button>
          </div>
        </aside>

        <!-- 02 上传图 -->
        <section class="col col--source">
          <p class="col-head">
            <span class="eyebrow">INPUT / 上传图</span>
            <span class="col-head__no">02</span>
          </p>

          <template v-if="activeMode === 'product'">
            <input
              ref="productInput"
              type="file"
              accept="image/*"
              class="product-file-input"
              @change="onProductPicked"
            />
            <div v-if="!productPreview" class="upload-empty">
              <button type="button" class="upload-empty__hit" @click="pickProduct">
                <span class="upload-empty__icon"><AppIcon name="upload" :size="22" /></span>
                <strong>放入产品照片</strong>
                <span>JPG / PNG，不超过 12MB</span>
              </button>
            </div>
            <template v-else>
              <div class="source-toolbar">
                <span class="source-file" :title="productFile?.name">{{ productFile?.name }}</span>
                <button type="button" class="text-link" @click="pickProduct">重新上传</button>
              </div>
              <div ref="surfaceEditor" class="product-surface" :style="productFrameStyle">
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
              <div class="source-note">
                <button type="button" class="text-link" @click="surfaceAdjusting = !surfaceAdjusting">
                  {{ surfaceAdjusting ? '收起微调' : '微调贴合范围' }}
                </button>
                <span>{{ surfaceAdjusting ? '拖动四个圆点，调整要印纹样的区域。' : '可印面已自动识别。' }}</span>
              </div>
            </template>
          </template>

          <div v-else class="source-ghost">
            <div class="format-frame" :style="{ aspectRatio: sizeRatio.value, maxWidth: sizeRatio.maxWidth }">
              <span class="format-frame__tag">{{ size }}</span>
              <p>底稿由程序生成<br />无需上传图片</p>
            </div>
            <p class="source-note">本次：{{ motif }} · {{ size }}{{ activeMode === 'basic' ? '' : ` · ${style}` }}</p>
          </div>

          <div class="reference">
            <p class="reference__head">
              <span>参考 · 同类馆藏</span>
              <span class="reference__count">{{ references.length }} 幅</span>
            </p>
            <div class="reference__strip">
              <RouterLink
                v-for="item in references"
                :key="item.id"
                :to="`/patterns/${item.id}`"
                class="reference__item"
                :title="`${item.name} · ${item.dynasty} · ${item.carrier}`"
              >
                <img :src="item.image" :alt="item.name" loading="lazy" />
              </RouterLink>
            </div>
            <p class="reference__note">只参考气质与配色，不复刻具体纹样。</p>
          </div>
        </section>

        <!-- 03 创作效果图 -->
        <section class="col col--result">
          <p class="col-head">
            <span class="eyebrow">OUTPUT / 创作效果图</span>
            <span class="col-head__no">{{ result ? `TASK #${result.id}` : '03' }}</span>
          </p>

          <div class="stage">
            <div v-if="stageState === 'idle'" class="format-frame format-frame--muted" :style="{ aspectRatio: sizeRatio.value, maxWidth: sizeRatio.maxWidth }">
              <span class="seal">待生成</span>
              <p>
                {{ isAuthenticated ? '按下「开始生成」，结果会落在这里。' : '登录后即可生成并留下记录。' }}
              </p>
              <RouterLink v-if="!isAuthenticated" to="/login" class="text-link">去登录</RouterLink>
            </div>

            <div
              v-else-if="stageState === 'loading'"
              class="format-frame format-frame--loading"
              :style="{ aspectRatio: sizeRatio.value, maxWidth: sizeRatio.maxWidth }"
            >
              <span class="scanner" aria-hidden="true"></span>
              <p>{{ statusText || '正在生成…' }}</p>
              <small>{{ activeModeMeta?.label }} · {{ motif }} · {{ size }}</small>
            </div>

            <figure v-else class="result-figure" :style="resultFrameStyle">
              <img :src="result.image" alt="生成结果" />
            </figure>
          </div>

          <div v-if="result" class="result-body">
            <p class="result-prompt">{{ result.prompt }}</p>
            <dl class="result-facts">
              <div>
                <dt>模式</dt>
                <dd>{{ modes.find((mode) => mode.id === result.mode)?.label }}</dd>
              </div>
              <div>
                <dt>模型</dt>
                <dd>{{ providerLabel(result.selfCheck?.diffusion?.provider) }}</dd>
              </div>
              <div>
                <dt>构图</dt>
                <dd>{{ compositionLabel(result.params?.composition) }}</dd>
              </div>
              <div>
                <dt>结构自检</dt>
                <dd>{{ Math.round((result.selfCheck?.final?.score || 0) * 100) }} / 100</dd>
              </div>
            </dl>
            <p v-if="result.params?.designConcept && result.params.designConcept !== result.prompt" class="result-concept">
              {{ result.params.designConcept }}
            </p>
            <details class="result-more">
              <summary>生成参数明细</summary>
              <dl class="result-facts result-facts--dense">
                <div><dt>扩散步数</dt><dd>{{ result.selfCheck?.diffusion?.steps || 0 }} 步</dd></div>
                <div><dt>img2img</dt><dd>{{ result.selfCheck?.diffusion?.strength || 0 }}</dd></div>
                <div><dt>结构条件</dt><dd>{{ result.params?.control || '—' }}</dd></div>
                <div><dt>重试次数</dt><dd>{{ Math.max(0, (result.selfCheck?.attempts?.length || 1) - 1) }}</dd></div>
                <div v-if="result.params?.productEdited"><dt>融合方式</dt><dd>Qwen 图像编辑</dd></div>
              </dl>
            </details>
            <p class="result-check" :class="{ 'is-warning': !result.selfCheck?.final?.passed }">
              {{ result.selfCheck?.final?.passed ? '结构自检通过：对称、覆盖率与主色在阈值内。' : '自检未完全通过，可换主色或构图重试。' }}
            </p>
            <a :href="result.image" download class="btn btn--primary result-download">
              <AppIcon name="arrow" :size="16" /> 下载 PNG
            </a>
          </div>
        </section>
      </div>
    </div>
  </div>
</template>

<style scoped>
.create-page {
  padding-top: 44px;
}

/* ---------- 三列工作台 ---------- */
.workbench {
  display: grid;
  grid-template-columns: minmax(280px, 320px) minmax(0, 1fr) minmax(0, 1.08fr);
  align-items: stretch;
  border: 1px solid var(--line);
  border-radius: var(--radius);
  background: rgba(242, 241, 236, 0.72);
  overflow: hidden;
}

.col {
  display: flex;
  min-width: 0;
  flex-direction: column;
  padding: 22px 22px 20px;
}

.col--params {
  border-right: 1px solid var(--line);
  background: rgba(214, 217, 212, 0.28);
}

.col--source {
  border-right: 1px solid var(--line);
}

.col-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--line);
}

.col-head .eyebrow {
  font-size: 12px;
  letter-spacing: 0.14em;
}

.col-head__no {
  color: var(--ink-mute);
  font-family: var(--serif);
  font-size: 13px;
  letter-spacing: 0.08em;
}

/* ---------- 模式切换 ---------- */
.mode-switch {
  display: grid;
  gap: 1px;
  margin-top: 14px;
  background: var(--line-soft);
}

.mode-switch__item {
  display: grid;
  grid-template-columns: 26px minmax(0, 1fr);
  grid-template-rows: auto auto;
  gap: 1px 8px;
  padding: 9px 10px 9px 8px;
  border: 0;
  border-left: 3px solid transparent;
  background: var(--paper-soft);
  text-align: left;
  transition: background 0.25s var(--ease), border-color 0.25s var(--ease);
}

.mode-switch__item:hover {
  background: rgba(175, 195, 198, 0.3);
}

.mode-switch__item.is-active {
  border-left-color: var(--accent-strong);
  background: var(--accent-pale);
}

.mode-switch__no {
  grid-row: span 2;
  padding-top: 2px;
  color: var(--ink-mute);
  font-family: var(--serif);
  font-size: 12px;
  letter-spacing: 0.08em;
}

.mode-switch__label {
  font-family: var(--serif);
  font-size: 16px;
  font-weight: 500;
  line-height: 1.3;
}

.mode-switch__item small {
  color: var(--ink-mute);
  font-size: 12px;
  line-height: 1.4;
}

.mode-hint {
  margin-top: 10px;
  color: var(--ink-mute);
  font-size: 12.5px;
  line-height: 1.6;
}

/* ---------- 参数组 ---------- */
.param {
  padding: 14px 0 0;
}

.param--inline {
  display: grid;
  grid-template-columns: 70px minmax(0, 1fr);
  align-items: center;
  gap: 10px;
}

.param .field-label {
  display: block;
  font-size: 12.5px;
  letter-spacing: 0.04em;
  white-space: nowrap;
}

.param .field-label small {
  color: var(--ink-mute);
  font-size: 11.5px;
}

.param .chip-row {
  gap: 6px;
  margin-top: 8px;
}

.param .chip {
  padding: 3px 9px;
  font-size: 13px;
}

.param .field-select {
  padding: 4px 0;
  font-size: 14px;
}

.color-row {
  display: flex;
  flex-wrap: wrap;
  gap: 7px 12px;
  margin-top: 8px;
}

.color-option {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--ink-soft);
  font-size: 13px;
  transition: color 0.25s var(--ease);
}

.color-option span {
  width: 15px;
  height: 15px;
  border: 2px solid transparent;
  border-radius: 50%;
  outline: 1px solid var(--line);
}

.color-option:hover {
  color: var(--ink);
}

.color-option.is-active span {
  border-color: var(--paper-soft);
  outline: 2px solid var(--accent-strong);
}

.param-foot {
  display: grid;
  gap: 10px;
  margin-top: auto;
  padding-top: 14px;
  border-top: 1px solid var(--line);
}

.foot-note {
  color: var(--ink-mute);
  font-size: 11.5px;
  line-height: 1.7;
}

.submit {
  width: 100%;
  min-height: 46px;
}

/* ---------- 上传图 ---------- */
.source-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-top: 12px;
  font-size: 13px;
}

.source-file {
  overflow: hidden;
  color: var(--ink-mute);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.source-toolbar .text-link {
  flex: 0 0 auto;
  padding: 0;
  border: 0;
  background: transparent;
  font-size: 13px;
}

.upload-empty {
  display: grid;
  flex: 1;
  align-items: stretch;
  padding: 14px 0;
}

.upload-empty__hit {
  display: grid;
  width: 100%;
  min-height: 240px;
  height: 100%;
  gap: 6px;
  place-items: center;
  align-content: center;
  padding: 40px 16px;
  border: 1px dashed var(--line);
  border-radius: var(--radius-sm);
  background: rgba(232, 231, 225, 0.5);
  color: var(--ink-soft);
  text-align: center;
  transition: border-color 0.25s var(--ease), background 0.25s var(--ease);
}

.upload-empty__hit:hover {
  border-color: var(--accent-strong);
  background: rgba(215, 225, 226, 0.5);
}

.upload-empty__hit strong {
  font-family: var(--serif);
  font-size: 17px;
  font-weight: 500;
}

.upload-empty__hit span {
  color: var(--ink-mute);
  font-size: 12.5px;
}

.upload-empty__icon {
  display: grid;
  width: 44px;
  height: 44px;
  margin-bottom: 2px;
  place-items: center;
  border: 1px solid var(--line);
  border-radius: 50%;
  color: var(--accent-strong);
}

.product-file-input {
  display: none;
}

.product-surface {
  position: relative;
  overflow: hidden;
  margin: 12px auto 0;
  border: 1px solid var(--line);
  background: var(--paper-deep);
  line-height: 0;
}

.product-surface img {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: contain;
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
  fill: rgba(49, 87, 97, 0.16);
  stroke: rgba(248, 245, 236, 0.95);
  stroke-width: 1;
  stroke-dasharray: 4 3;
  vector-effect: non-scaling-stroke;
}

.surface-handle {
  position: absolute;
  width: 18px;
  height: 18px;
  padding: 0;
  transform: translate(-50%, -50%);
  border: 2px solid var(--paper-soft);
  border-radius: 50%;
  background: var(--accent-strong);
  box-shadow: 0 2px 8px rgba(23, 34, 38, 0.3);
  cursor: grab;
  touch-action: none;
}

.surface-handle:active {
  cursor: grabbing;
}

/* ---------- 非上传模式的格式占位 ---------- */
.source-ghost {
  display: grid;
  flex: 1;
  align-content: center;
  gap: 12px;
  padding-top: 16px;
}

.format-frame {
  position: relative;
  display: grid;
  width: 100%;
  margin-inline: auto;
  place-content: center;
  gap: 8px;
  padding: 18px;
  border: 1px dashed var(--line);
  border-radius: 6px;
  background: rgba(232, 231, 225, 0.55);
  text-align: center;
}

.format-frame p {
  color: var(--ink-mute);
  font-size: 13px;
  line-height: 1.8;
}

.format-frame__tag {
  position: absolute;
  top: 9px;
  left: 10px;
  color: var(--ink-mute);
  font-size: 11px;
  letter-spacing: 0.08em;
}

.format-frame .seal {
  justify-self: center;
  padding: 5px 9px;
  border: 1px solid var(--accent-strong);
  color: var(--accent-strong);
  font-family: var(--serif);
  font-size: 13px;
  letter-spacing: 0.14em;
}

.format-frame--muted {
  background: rgba(214, 217, 212, 0.34);
}

.format-frame--loading {
  border-style: solid;
  background: rgba(215, 225, 226, 0.42);
}

.format-frame--loading small {
  color: var(--ink-mute);
  font-size: 11.5px;
  letter-spacing: 0.06em;
}

.scanner {
  position: absolute;
  inset: 0 auto 0 0;
  width: 38%;
  background: linear-gradient(90deg, transparent, rgba(49, 87, 97, 0.14), transparent);
  animation: sweep 1.6s var(--ease) infinite;
}

@keyframes sweep {
  from {
    transform: translateX(-100%);
  }
  to {
    transform: translateX(320%);
  }
}

.source-note {
  display: flex;
  align-items: baseline;
  gap: 10px;
  color: var(--ink-mute);
  font-size: 12.5px;
  line-height: 1.7;
}

.source-note .text-link {
  flex: 0 0 auto;
  padding: 0;
  border: 0;
  background: transparent;
  font-size: 12.5px;
}

/* ---------- 参考图片 ---------- */
.reference {
  margin-top: auto;
  padding-top: 16px;
  border-top: 1px solid var(--line-soft);
}

.reference__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  color: var(--ink-mute);
  font-size: 11.5px;
  letter-spacing: 0.1em;
}

.reference__count {
  letter-spacing: 0.04em;
}

.reference__strip {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 6px;
  margin-top: 8px;
}

.reference__item {
  overflow: hidden;
  border: 1px solid var(--line-soft);
  background: var(--paper-deep);
  transition: border-color 0.25s var(--ease), transform 0.25s var(--ease);
}

.reference__item:hover {
  border-color: var(--accent-strong);
  transform: translateY(-2px);
}

.reference__item img {
  width: 100%;
  aspect-ratio: 1;
  object-fit: cover;
}

.reference__note {
  margin-top: 7px;
  color: var(--ink-mute);
  font-size: 11.5px;
  line-height: 1.6;
}

/* ---------- 效果图 ---------- */
.stage {
  display: grid;
  flex: 1;
  align-content: center;
  padding: 16px 0;
  min-height: 240px;
}

.result-figure {
  display: grid;
  width: 100%;
  margin: 0 auto;
  place-items: center;
  border: 1px solid var(--line);
  border-radius: 6px;
  background-color: var(--paper-soft);
  background-image: linear-gradient(45deg, rgba(49, 87, 97, 0.06) 25%, transparent 25%),
    linear-gradient(-45deg, rgba(49, 87, 97, 0.06) 25%, transparent 25%),
    linear-gradient(45deg, transparent 75%, rgba(49, 87, 97, 0.06) 75%),
    linear-gradient(-45deg, transparent 75%, rgba(49, 87, 97, 0.06) 75%);
  background-position: 0 0, 0 10px, 10px -10px, -10px 0;
  background-size: 20px 20px;
}

.result-figure img {
  width: 100%;
  height: 100%;
  object-fit: contain;
}

.result-body {
  display: grid;
  gap: 12px;
  padding-top: 14px;
  border-top: 1px solid var(--line-soft);
}

.result-prompt {
  display: -webkit-box;
  overflow: hidden;
  color: var(--ink-soft);
  font-size: 12.5px;
  line-height: 1.75;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}

.result-facts {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0;
  margin: 0;
}

.result-facts div {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  padding: 7px 0;
  border-bottom: 1px dotted var(--line-soft);
}

.result-facts div:nth-child(even) {
  padding-left: 12px;
  border-left: 1px dotted var(--line-soft);
}

.result-facts div:nth-child(odd) {
  padding-right: 12px;
}

.result-facts dt {
  color: var(--ink-mute);
  font-size: 12px;
}

.result-facts dd {
  margin: 0;
  color: var(--ink);
  font-size: 12.5px;
  text-align: right;
}

.result-facts--dense {
  grid-template-columns: minmax(0, 1fr);
  margin-top: 8px;
}

.result-concept {
  padding-left: 10px;
  border-left: 2px solid var(--accent-soft);
  color: var(--ink-soft);
  font-size: 12.5px;
  line-height: 1.8;
}

.result-more summary {
  color: var(--accent-strong);
  font-size: 12.5px;
  cursor: pointer;
}

.result-check {
  color: var(--ink-mute);
  font-size: 12px;
  line-height: 1.7;
}

.result-check.is-warning {
  color: var(--accent-deep);
}

.result-download {
  justify-self: start;
  min-height: 38px;
  padding: 7px 16px;
  font-size: 14px;
}

.form-notice {
  margin-top: 10px;
  padding-left: 10px;
  border-left: 2px solid var(--accent-soft);
  color: var(--ink-soft);
  font-size: 12.5px;
  line-height: 1.7;
}

/* ---------- 响应式 ---------- */
@media (max-width: 1180px) {
  .workbench {
    grid-template-columns: minmax(260px, 292px) minmax(0, 1fr) minmax(0, 1fr);
  }

  .col {
    padding: 18px 16px 16px;
  }
}

@media (max-width: 1020px) {
  .workbench {
    grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  }

  .col--params {
    grid-column: 1 / -1;
    border-right: 0;
    border-bottom: 1px solid var(--line);
  }

  .param-foot {
    margin-top: 16px;
  }

  .col--source {
    border-right: 1px solid var(--line);
  }

  .mode-switch {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }

  .mode-switch__item {
    grid-template-columns: minmax(0, 1fr);
    border-left: 0;
    border-top: 3px solid transparent;
  }

  .mode-switch__item.is-active {
    border-top-color: var(--accent-strong);
  }

  .mode-switch__no {
    grid-row: auto;
  }

  .param--inline,
  .param .chip-row,
  .color-row {
    max-width: 620px;
  }
}

@media (max-width: 760px) {
  .workbench {
    grid-template-columns: minmax(0, 1fr);
  }

  .col--params,
  .col--source {
    border-right: 0;
    border-bottom: 1px solid var(--line);
  }

  .mode-switch__item small {
    font-size: 11px;
  }
}
</style>
