<script setup>
import { computed, nextTick, onBeforeUnmount, ref } from 'vue'
import { useRouter } from 'vue-router'
import AppIcon from './AppIcon.vue'
import { useAuth } from '../lib/auth'
import { apiFetch } from '../lib/api'
import { notify } from '../lib/toast'
import { patterns } from '../data/patterns'

const router = useRouter()
const { isAuthenticated } = useAuth()
const open = ref(false)
const input = ref('')
const thinking = ref(false)
const body = ref(null)
const panel = ref(null)
const panelPosition = ref(null)
const dragging = ref(false)
const dragOffset = ref({ x: 0, y: 0 })
const backend = ref('')
const conversationEpoch = ref(0)
const messages = ref([
  {
    role: 'bot',
    text: '我是纹脉助手，基于馆藏档案检索作答。可以问纹样类别、朝代、载体或馆藏出处。',
    links: [],
    caption: '',
  },
])

function resetConversation() {
  conversationEpoch.value += 1
  messages.value = [
    {
      role: 'bot',
      text: '我是纹脉助手，基于馆藏档案检索作答。可以问纹样类别、朝代、载体或馆藏出处。',
      links: [],
      caption: '',
    },
  ]
  input.value = ''
  thinking.value = false
  backend.value = ''
  nextTick(() => scrollToBottom())
}

const quickQuestions = ['云纹相关的馆藏有哪些？', '花卉纹常见在什么载体上？']
const status = computed(() => backend.value || '馆藏知识库')
const history = computed(() =>
  messages.value
    .slice(1)
    .filter((item) => item.text)
    .slice(-6)
    .map((item) => ({
      role: item.role === 'user' ? 'user' : 'assistant',
      content: item.text,
    })),
)

async function scrollToBottom() {
  await nextTick()
  if (body.value) body.value.scrollTop = body.value.scrollHeight
}

// 后端不可用时的本地兜底：只在已随包分发的示例档案里做关键词匹配
function localSearch(question) {
  const tokens = [...new Set(patterns.flatMap((item) => [
    item.motifType,
    item.dynasty,
    item.carrier,
    item.name,
  ]))].filter(Boolean)
  const knownTerms = tokens.filter((token) => question.includes(token))
  const terms = knownTerms.length
    ? knownTerms
    : question
    .replace(/[？?，,。.\s]/g, ' ')
    .split(' ')
    .filter((term) => term.length > 1)
  const matches = patterns.filter((item) => {
    const text = [
      item.name,
      item.originalTitle,
      item.motifType,
      item.secondary,
      item.dynasty,
      item.carrier,
      item.description,
    ].join(' ')
    return terms.some((term) => text.includes(term))
  })
  return matches.slice(0, 4)
}

function citationLink(item, index) {
  const isKnowledge = String(item.pattern_id || '').startsWith('knowledge:')
  return {
    label: `[${item.index || index + 1}] ${item.title}`,
    id: isKnowledge ? '' : item.pattern_id,
    meta: isKnowledge ? '基础知识条目' : [item.dynasty, item.carrier, item.motif_type].filter(Boolean).join(' · '),
  }
}

async function ask(question) {
  if (!isAuthenticated.value) {
    requireLogin()
    open.value = false
    return
  }
  if (!question.trim() || thinking.value) return
  const priorHistory = history.value
  const epoch = conversationEpoch.value
  messages.value.push({ role: 'user', text: question.trim(), links: [], caption: '' })
  input.value = ''
  thinking.value = true
  scrollToBottom()

  const payload = { question, history: priorHistory }
  try {
    const data = await apiFetch('/api/chat', {
      method: 'POST',
      body: JSON.stringify(payload),
    })
    if (epoch !== conversationEpoch.value) return
    const citations = (data.citations || []).slice(0, 4).map(citationLink)
    backend.value = data.meta?.embedding ? `已连接 · ${data.meta.embedding}` : '已连接馆藏知识库'
    const generator = data.meta?.generator?.provider === 'llm' ? '' : '（证据模板作答）'
    messages.value.push({
      role: 'bot',
      text: data.answer || '接口没有返回答案。',
      links: citations,
      caption: citations.length
        ? `引用 ${citations.length} 条 · 检索范围 ${data.meta?.documents ?? 0} 条${generator}`
        : `检索范围 ${data.meta?.documents ?? 0} 条档案`,
    })
  } catch (error) {
    if (epoch !== conversationEpoch.value) return
    const local = localSearch(question)
    messages.value.push({
      role: 'bot',
      text: local.length
        ? `知识库接口暂时不可用，先在本地示例档案中找到 ${local.length} 条相关记录。`
        : '知识库接口暂时不可用，本地样本中也没有找到对应记录。请确认后端已启动。',
      links: local.map((item) => ({ label: item.name, id: item.id, meta: '' })),
      caption: '',
    })
  }

  if (epoch !== conversationEpoch.value) return
  thinking.value = false
  scrollToBottom()
}

function useQuick(question) {
  ask(question)
}

function requireLogin() {
  notify('请先登录个人账号', 'warning')
  router.push({
    path: '/login',
    query: { redirect: router.currentRoute.value.fullPath },
  })
}

function toggleAssistant() {
  if (!isAuthenticated.value) {
    requireLogin()
    return
  }
  open.value = !open.value
}

function openLink(link) {
  if (link.id) {
    router.push(`/patterns/${link.id}`)
    open.value = false
  }
}

const panelStyle = computed(() => {
  if (!panelPosition.value) return {}
  return {
    left: `${panelPosition.value.left}px`,
    top: `${panelPosition.value.top}px`,
    right: 'auto',
    bottom: 'auto',
  }
})

function clampPanelPosition(left, top) {
  if (!panel.value) return { left, top }
  const width = panel.value.offsetWidth
  const height = panel.value.offsetHeight
  const margin = 8
  return {
    left: Math.min(Math.max(margin, left), Math.max(margin, window.innerWidth - width - margin)),
    top: Math.min(Math.max(margin, top), Math.max(margin, window.innerHeight - height - margin)),
  }
}

function movePanel(event) {
  if (!dragging.value) return
  const next = clampPanelPosition(
    event.clientX - dragOffset.value.x,
    event.clientY - dragOffset.value.y,
  )
  panelPosition.value = next
}

function stopPanelDrag() {
  dragging.value = false
  window.removeEventListener('pointermove', movePanel)
  window.removeEventListener('pointerup', stopPanelDrag)
}

function startPanelDrag(event) {
  if (!panel.value || event.target.closest('button')) return
  event.preventDefault()
  const rect = panel.value.getBoundingClientRect()
  dragOffset.value = { x: event.clientX - rect.left, y: event.clientY - rect.top }
  panelPosition.value = { left: rect.left, top: rect.top }
  dragging.value = true
  window.addEventListener('pointermove', movePanel)
  window.addEventListener('pointerup', stopPanelDrag, { once: true })
}

function keepPanelVisible() {
  if (!panelPosition.value || !panel.value) return
  panelPosition.value = clampPanelPosition(panelPosition.value.left, panelPosition.value.top)
}

window.addEventListener('resize', keepPanelVisible)

onBeforeUnmount(() => {
  stopPanelDrag()
  window.removeEventListener('resize', keepPanelVisible)
})
</script>

<template>
  <div class="assistant">
    <transition name="panel">
      <section v-if="open" ref="panel" class="assistant-panel" :style="panelStyle" aria-label="纹脉助手">
        <header class="assistant-head" title="拖动窗口" @pointerdown="startPanelDrag">
          <div>
            <span class="eyebrow">ASSISTANT / 纹脉助手</span>
            <strong>{{ status }}</strong>
          </div>
          <div class="assistant-actions">
            <button class="reset-button" type="button" aria-label="重置对话" title="清空当前对话" @pointerdown.stop @click="resetConversation">
              重置
            </button>
            <button class="icon-button" aria-label="关闭助手" @pointerdown.stop @click="open = false">
              <AppIcon name="close" :size="18" />
            </button>
          </div>
        </header>

        <div ref="body" class="assistant-body">
          <div v-for="(message, index) in messages" :key="index" class="message" :class="`message--${message.role}`">
            <p>{{ message.text }}</p>
            <div v-if="message.links?.length" class="message-links">
              <button v-for="link in message.links" :key="link.label" @click="openLink(link)">
                <span>{{ link.label }}</span>
                <small v-if="link.meta">{{ link.meta }}</small>
                <AppIcon name="arrow" :size="12" />
              </button>
            </div>
            <p v-if="message.caption" class="message-caption">{{ message.caption }}</p>
          </div>
          <div v-if="thinking" class="message message--bot">
            <p class="thinking">正在查找档案…</p>
          </div>
        </div>

        <div class="assistant-quick">
          <span class="assistant-quick__label">试着问：</span>
          <button v-for="question in quickQuestions" :key="question" @click="useQuick(question)">
            {{ question }}
          </button>
        </div>

        <form class="assistant-form" @submit.prevent="ask(input)">
          <textarea v-model="input" rows="2" placeholder="问一条纹样的来路…" @keydown.enter.exact.prevent="ask(input)"></textarea>
          <button type="submit" aria-label="发送问题" :disabled="thinking">
            <AppIcon name="arrow" :size="17" />
          </button>
        </form>
      </section>
    </transition>

    <button class="assistant-trigger" :class="{ 'is-open': open }" @click="toggleAssistant">
      <AppIcon name="chat" :size="19" />
      <span>纹脉助手</span>
    </button>
  </div>
</template>

<style scoped>
.assistant {
  position: fixed;
  z-index: 120;
  right: 24px;
  bottom: 24px;
}

.assistant-trigger {
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 42px;
  padding: 0 15px;
  border: 1px solid var(--terracotta);
  border-radius: 999px;
  background: var(--terracotta);
  color: var(--paper-soft);
  font-size: 18px;
  box-shadow: 0 8px 24px rgba(46, 42, 36, 0.2);
  transition: background 0.3s var(--ease), transform 0.3s var(--ease);
}

.assistant-trigger:hover,
.assistant-trigger.is-open {
  background: var(--moss);
  border-color: var(--moss);
  transform: translateY(-2px);
}

.assistant-panel {
  position: fixed;
  right: 24px;
  bottom: 80px;
  display: flex;
  width: min(430px, calc(100vw - 32px));
  height: min(620px, calc(100vh - 120px));
  flex-direction: column;
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: 20px;
  background: var(--paper-soft);
  box-shadow: 0 20px 55px rgba(46, 42, 36, 0.2);
}

.assistant-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 14px;
  padding: 16px 17px 13px;
  border-top: 4px solid var(--ochre);
  border-bottom: 1px solid var(--line);
  background: var(--moss-deep);
  color: var(--paper-soft);
  cursor: grab;
  touch-action: none;
  user-select: none;
}

.assistant-head:active {
  cursor: grabbing;
}

.assistant-head div {
  display: grid;
  gap: 4px;
}

.assistant-head .assistant-actions {
  display: flex;
  align-items: center;
  gap: 2px;
}

.reset-button {
  min-width: 42px;
  height: 26px;
  padding: 0 7px;
  border: 1px solid rgba(242, 241, 236, 0.28);
  border-radius: 999px;
  background: transparent;
  color: rgba(242, 241, 236, 0.9);
  font-size: 14px;
  letter-spacing: 0.04em;
}

.reset-button:hover {
  border-color: rgba(242, 241, 236, 0.7);
  background: rgba(242, 241, 236, 0.1);
}

.assistant-head strong {
  font-family: var(--serif);
  font-size: 19px;
  font-weight: 500;
}

.assistant-head .eyebrow {
  color: rgba(242, 241, 236, 0.84);
}

.icon-button {
  display: grid;
  width: 28px;
  height: 28px;
  place-items: center;
  border: 0;
  background: transparent;
  color: var(--paper-soft);
}

.assistant-body {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 12px;
  overflow-y: auto;
  padding: 16px;
}

.message {
  max-width: 88%;
  padding: 9px 11px;
  border-radius: 11px;
  font-size: 18px;
  line-height: 1.8;
}

.message--bot {
  align-self: flex-start;
  border: 1px solid var(--line-soft);
  background: rgba(232, 231, 225, 0.72);
}

.message--user {
  align-self: flex-end;
  background: var(--terracotta);
  color: var(--paper-soft);
}

.message-links {
  display: grid;
  gap: 4px;
  margin-top: 7px;
}

.message-links button {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  width: fit-content;
  border: 0;
  border-bottom: 1px solid var(--line);
  background: transparent;
  color: var(--terracotta);
  font-size: 18px;
  text-align: left;
}

.message p {
  white-space: pre-line;
}

.message-caption {
  margin: 6px 0 0;
  color: var(--ink-mute);
  font-size: 13px;
}

.message-links button small {
  margin-left: 6px;
  color: var(--ink-mute);
  font-size: 12px;
}

.thinking {
  color: var(--ink-mute);
}

.assistant-quick {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  padding: 0 13px 10px;
}

.assistant-quick__label {
  color: var(--ink-mute);
  font-size: 17px;
  white-space: nowrap;
}

.assistant-quick button {
  padding: 4px 8px;
  border: 1px solid var(--line);
  border-radius: 999px;
  background: transparent;
  color: var(--ink-mute);
  font-size: 18px;
}

.assistant-quick button:hover {
  border-color: var(--moss);
  color: var(--accent-strong);
}

.assistant-form {
  display: flex;
  gap: 8px;
  padding: 11px 13px;
  border-top: 1px solid var(--line);
}

.assistant-form textarea {
  flex: 1;
  min-width: 0;
  resize: none;
  border: 0;
  background: transparent;
  font-size: 18px;
  line-height: 1.6;
  outline: none;
}

.assistant-form textarea::placeholder {
  color: var(--ink-mute);
}

.assistant-form button {
  display: grid;
  width: 32px;
  height: 32px;
  flex: 0 0 auto;
  place-items: center;
  align-self: flex-end;
  border: 1px solid var(--terracotta);
  border-radius: 50%;
  background: var(--terracotta);
  color: var(--paper-soft);
}

.panel-enter-active,
.panel-leave-active {
  transition: opacity 0.3s var(--ease), transform 0.3s var(--ease);
}

.panel-enter-from,
.panel-leave-to {
  opacity: 0;
  transform: translateY(12px);
}

@media (max-width: 500px) {
  .assistant {
    right: 14px;
    bottom: 14px;
  }
}
</style>
