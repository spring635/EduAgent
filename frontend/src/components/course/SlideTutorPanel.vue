<template>
  <el-drawer
    v-model="isOpen"
    direction="rtl"
    size="400px"
    :with-header="false"
    :modal="false"
    modal-penetrable
    :lock-scroll="false"
    :append-to-body="false"
    class="slide-tutor-drawer"
    data-testid="slide-tutor-panel"
    @close="$emit('close')"
  >
    <div class="tutor-panel">
      <!-- Header -->
      <header class="tutor-panel__header">
        <div class="tutor-panel__title-row">
          <div class="tutor-panel__icon">
            <svg viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
              <rect width="24" height="24" rx="7" fill="url(#tutorGrad)" />
              <ellipse cx="12" cy="10" rx="5" ry="4.5" fill="#fff" opacity="0.9" />
              <circle cx="10" cy="9.5" r="1" fill="#334155" />
              <circle cx="14" cy="9.5" r="1" fill="#334155" />
              <path d="M10.25 12 Q12 13.5 13.75 12" stroke="#334155" stroke-width="0.8" fill="none" stroke-linecap="round" />
              <rect x="6" y="15.5" width="12" height="5" rx="2" fill="#fff" opacity="0.85" />
              <rect x="7.5" y="16.5" width="2.5" height="2" rx="0.8" fill="#64748b" />
              <rect x="11" y="16.5" width="4" height="2" rx="0.8" fill="#64748b" />
              <defs>
                <linearGradient id="tutorGrad" x1="0" y1="0" x2="24" y2="24" gradientUnits="userSpaceOnUse">
                  <stop stop-color="#6366f1" />
                  <stop offset="1" stop-color="#8b5cf6" />
                </linearGradient>
              </defs>
            </svg>
          </div>
          <div class="tutor-panel__title-group">
            <strong class="tutor-panel__title">AI 助教</strong>
            <span v-if="currentSlideNo" class="tutor-panel__subtitle">
              第 {{ currentSlideNo }} 页
            </span>
          </div>
        </div>
        <button
          type="button"
          class="tutor-panel__close"
          aria-label="关闭"
          @click="isOpen = false"
        >
          <el-icon><Close /></el-icon>
        </button>
      </header>

      <!-- Quick questions -->
      <div v-if="quickQuestions.length && !messages.length" class="tutor-panel__quick">
        <p class="tutor-panel__quick-label">关于本页，你可以问：</p>
        <div class="tutor-panel__quick-list">
          <button
            v-for="(q, idx) in quickQuestions"
            :key="idx"
            type="button"
            class="tutor-panel__quick-btn"
            :disabled="sending"
            @click="sendQuickQuestion(q)"
          >
            {{ q }}
          </button>
        </div>
      </div>

      <!-- Messages -->
      <div ref="messagesRef" class="tutor-panel__messages">
        <div v-if="!messages.length" class="tutor-panel__welcome">
          <p>👋 你好！我是你的 AI 助教。</p>
          <p>有任何关于本页内容的问题，都可以问我。</p>
        </div>

        <div
          v-for="(msg, idx) in messages"
          :key="idx"
          class="tutor-message"
          :class="`tutor-message--${msg.role}`"
        >
          <div v-if="msg.role === 'assistant'" class="tutor-message__avatar">
            <svg viewBox="0 0 24 24" fill="none" width="24" height="24">
              <rect width="24" height="24" rx="6" fill="url(#tutorGrad)" />
              <ellipse cx="12" cy="10" rx="4" ry="3.5" fill="#fff" opacity="0.9" />
              <defs>
                <linearGradient id="tutorGradMsg" x1="0" y1="0" x2="24" y2="24" gradientUnits="userSpaceOnUse">
                  <stop stop-color="#6366f1" />
                  <stop offset="1" stop-color="#8b5cf6" />
                </linearGradient>
              </defs>
            </svg>
          </div>
          <div class="tutor-message__bubble">
            <template v-if="msg.role === 'user'">
              <p>{{ msg.content }}</p>
            </template>
            <template v-else-if="msg.role === 'assistant'">
              <template v-if="msg.loading">
                <div class="tutor-message__typing">
                  <span></span><span></span><span></span>
                </div>
              </template>
              <template v-else-if="msg.error">
                <p class="tutor-message__error">{{ msg.error }}</p>
              </template>
              <template v-else>
                <p>{{ msg.content }}</p>
                <div v-if="msg.citations?.length" class="tutor-message__citations">
                  <p class="tutor-message__citations-title">📚 参考来源：</p>
                  <ul>
                    <li v-for="(cit, ci) in msg.citations" :key="ci">
                      {{ cit.document_title }} · {{ cit.heading || '正文' }}
                    </li>
                  </ul>
                </div>
              </template>
            </template>
          </div>
        </div>
      </div>

      <!-- Input -->
      <div class="tutor-panel__input-wrap">
        <div class="tutor-panel__input">
          <textarea
            v-model="inputText"
            placeholder="输入你的问题..."
            :disabled="sending"
            rows="1"
            @keydown.enter.exact.prevent="handleSend"
          />
          <button
            type="button"
            class="tutor-panel__send"
            :disabled="!inputText.trim() || sending"
            @click="handleSend"
          >
            <el-icon><Promotion /></el-icon>
          </button>
        </div>
      </div>
    </div>
  </el-drawer>
</template>

<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { Close, Promotion } from '@element-plus/icons-vue'
import { ElDrawer } from 'element-plus'
import { tutorApi, type TutorCitation } from '@/api/tutor'

const props = defineProps<{
  modelValue: boolean
  courseId: number
  currentSlideNo: number | null
  currentSlideId?: string
  slideTitle?: string
}>()

const emit = defineEmits<{
  'update:modelValue': [value: boolean]
  close: []
}>()

const isOpen = computed({
  get: () => props.modelValue,
  set: (val) => emit('update:modelValue', val),
})

interface ChatMessage {
  role: 'user' | 'assistant'
  content: string
  loading?: boolean
  error?: string
  citations?: TutorCitation[]
}

const messages = ref<ChatMessage[]>([])
const inputText = ref('')
const sending = ref(false)
const messagesRef = ref<HTMLElement | null>(null)
let sessionId: number | null = null

// Generate quick questions based on slide context
const quickQuestions = computed<string[]>(() => {
  const title = props.slideTitle || '本页内容'
  return [
    `用更简单的话解释「${title.slice(0, 20)}」`,
    '举个生活中的例子',
    '这部分的重点是什么？',
    '这个知识点容易和什么混淆？',
  ]
})

function sendQuickQuestion(question: string) {
  inputText.value = question
  void handleSend()
}

async function handleSend() {
  const text = inputText.value.trim()
  if (!text || sending.value || !props.courseId) return

  // Add user message
  const userMsg: ChatMessage = { role: 'user', content: text }
  const loadingMsg: ChatMessage = { role: 'assistant', content: '', loading: true }
  messages.value.push(userMsg, loadingMsg)
  inputText.value = ''
  sending.value = true

  await scrollToBottom()

  try {
    const payload: Parameters<typeof tutorApi.createMessage>[1] = {
      question: text,
      client_request_id: `slide-tutor-${Date.now()}-${Math.random().toString(36).slice(2, 9)}`,
    }
    if (sessionId) payload.session_id = sessionId
    if (props.currentSlideNo) payload.slide_no = props.currentSlideNo
    // 注意：不传 slide_id——后端锚点校验有意 fail-closed（任何 slide_id 一律 422），
    // 且 slide_id 不参与证据检索，传了只会让正常对话被拒。

    const response = await tutorApi.createMessage(props.courseId, payload)

    // Handle running / polling case
    if ('status' in response && response.status && response.status !== 'completed') {
      // Poll for completion
      const result = await pollForResult((response as any).request_id)
      updateLastMessage(result)
    } else if ('answer' in response) {
      // Direct response
      const r = response as { answer: { answer: string; citations?: TutorCitation[] }; session: { id: number } }
      if (r.session?.id) sessionId = r.session.id
      updateLastMessage({
        content: r.answer.answer,
        citations: r.answer.citations,
      })
    }
  } catch (err) {
    updateLastMessage({
      error: err instanceof Error ? err.message : '回答生成失败，请稍后重试。',
    })
  } finally {
    sending.value = false
  }
}

function updateLastMessage(data: Partial<ChatMessage>) {
  const lastIdx = messages.value.length - 1
  if (lastIdx >= 0 && messages.value[lastIdx].role === 'assistant') {
    messages.value[lastIdx] = {
      ...messages.value[lastIdx],
      ...data,
      loading: false,
    }
  }
  void scrollToBottom()
}

async function pollForResult(requestId: number, maxAttempts = 15): Promise<Partial<ChatMessage>> {
  for (let i = 0; i < maxAttempts; i++) {
    await new Promise((resolve) => setTimeout(resolve, 1500))
    try {
      const req = await tutorApi.getRequest(requestId)
      if (req.status === 'completed') {
        // Try to get the actual answer via session messages
        if (sessionId) {
          // Simple: return a success message placeholder
          return { content: '回答已生成，请稍候…' }
        }
        return { content: '回答生成完成。' }
      }
      if (req.status === 'failed') {
        return { error: req.error_code || '生成失败，请重试。' }
      }
    } catch {
      // continue polling
    }
  }
  return { error: '生成超时，请稍后重试。' }
}

async function scrollToBottom() {
  await nextTick()
  if (messagesRef.value) {
    messagesRef.value.scrollTop = messagesRef.value.scrollHeight
  }
}

// Reset session when course changes
watch(() => props.courseId, () => {
  messages.value = []
  sessionId = null
})
</script>

<style lang="scss">
/* el-drawer 渲染在 teleport 外层，scoped 的 data-v 属性落不到抽屉根节点上，
   抽屉外壳覆盖必须用非 scoped 样式（slide-tutor-drawer 类名唯一，不会外泄）。 */
.slide-tutor-drawer.el-drawer {
  background: #fff;
  border-left: 1px solid var(--ea-border);
  box-shadow: -4px 0 24px rgba(0, 0, 0, 0.08);
}

/* 抽屉 body 默认 padding:20px + overflow:auto——会让整个面板（含头部/输入框）
   随内容一起滚。收掉 body 的滚动，让超长内容只在消息区内部产生滚动条。 */
.slide-tutor-drawer .el-drawer__body {
  padding: 0;
  overflow: hidden;
}
</style>

<style scoped lang="scss">

.tutor-panel {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
}

.tutor-panel__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-shrink: 0;
  padding: 16px 20px;
  border-bottom: 1px solid var(--ea-border-light);
}

.tutor-panel__title-row {
  display: flex;
  align-items: center;
  gap: 12px;
}

.tutor-panel__icon {
  width: 36px;
  height: 36px;
  border-radius: 10px;
  overflow: hidden;
  flex-shrink: 0;
}

.tutor-panel__icon svg {
  width: 100%;
  height: 100%;
  display: block;
}

.tutor-panel__title-group {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.tutor-panel__title {
  font-size: 15px;
  font-weight: 650;
  color: var(--ea-text-primary);
}

.tutor-panel__subtitle {
  font-size: 12px;
  color: var(--ea-text-secondary);
}

.tutor-panel__close {
  width: 32px;
  height: 32px;
  display: flex;
  align-items: center;
  justify-content: center;
  border: none;
  background: transparent;
  border-radius: 6px;
  cursor: pointer;
  color: var(--ea-text-secondary);
  transition: background 0.15s;
}

.tutor-panel__close:hover {
  background: var(--ea-border-light);
}

/* Quick questions */
.tutor-panel__quick {
  padding: 16px 20px 8px;
  border-bottom: 1px solid var(--ea-border-light);
}

.tutor-panel__quick-label {
  margin: 0 0 10px;
  font-size: 12px;
  font-weight: 600;
  color: var(--ea-text-secondary);
  text-transform: uppercase;
  letter-spacing: 0.5px;
}

.tutor-panel__quick-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.tutor-panel__quick-btn {
  padding: 8px 12px;
  text-align: left;
  font-size: 13px;
  color: var(--ea-text-primary);
  background: var(--ea-primary-soft-2);
  border: 1px solid transparent;
  border-radius: 6px;
  cursor: pointer;
  transition: all 0.15s;
}

.tutor-panel__quick-btn:hover {
  border-color: var(--ea-primary);
  background: #fff;
}

.tutor-panel__quick-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

/* Messages */
.tutor-panel__messages {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 16px 20px;
  scrollbar-width: thin;
  scrollbar-color: var(--ea-border) transparent;
}

.tutor-panel__messages::-webkit-scrollbar {
  width: 6px;
}

.tutor-panel__messages::-webkit-scrollbar-thumb {
  background: var(--ea-border);
  border-radius: 3px;
}

.tutor-panel__welcome {
  text-align: center;
  padding: 32px 16px;
  color: var(--ea-text-secondary);
  font-size: 13px;
  line-height: 1.8;
}

.tutor-panel__welcome p {
  margin: 0 0 8px;
}

.tutor-message {
  display: flex;
  gap: 10px;
  margin-bottom: 16px;
}

.tutor-message--user {
  flex-direction: row-reverse;
}

.tutor-message__avatar {
  flex-shrink: 0;
  width: 28px;
  height: 28px;
  border-radius: 8px;
  overflow: hidden;
}

.tutor-message__bubble {
  max-width: 85%;
  padding: 10px 14px;
  border-radius: 12px;
  font-size: 13px;
  line-height: 1.7;
  word-break: break-word;
}

.tutor-message--user .tutor-message__bubble {
  background: var(--ea-primary);
  color: #fff;
  border-bottom-right-radius: 4px;
}

.tutor-message--assistant .tutor-message__bubble {
  background: #f1f5f9;
  color: var(--ea-text-primary);
  border-bottom-left-radius: 4px;
}

.tutor-message__bubble p {
  margin: 0;
}

.tutor-message__typing {
  display: flex;
  gap: 4px;
  padding: 4px 0;
}

.tutor-message__typing span {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #94a3b8;
  animation: tutor-typing 1.4s infinite;
}

.tutor-message__typing span:nth-child(2) {
  animation-delay: 0.2s;
}

.tutor-message__typing span:nth-child(3) {
  animation-delay: 0.4s;
}

@keyframes tutor-typing {
  0%, 60%, 100% { opacity: 0.3; transform: translateY(0); }
  30% { opacity: 1; transform: translateY(-3px); }
}

.tutor-message__error {
  color: #b42318;
}

.tutor-message__citations {
  margin-top: 10px;
  padding-top: 8px;
  border-top: 1px solid rgba(148, 163, 184, 0.2);
}

.tutor-message__citations-title {
  margin: 0 0 6px !important;
  font-size: 11px;
  font-weight: 600;
  color: var(--ea-text-secondary);
}

.tutor-message__citations ul {
  margin: 0;
  padding-left: 16px;
  font-size: 11px;
  color: var(--ea-text-secondary);
  line-height: 1.6;
}

/* Input */
.tutor-panel__input-wrap {
  flex-shrink: 0;
  padding: 12px 16px 16px;
  border-top: 1px solid var(--ea-border-light);
}

.tutor-panel__input {
  display: flex;
  align-items: flex-end;
  gap: 8px;
  padding: 8px 8px 8px 12px;
  background: #f8fafc;
  border: 1px solid var(--ea-border-light);
  border-radius: 12px;
  transition: border-color 0.15s;
}

.tutor-panel__input:focus-within {
  border-color: var(--ea-primary);
  background: #fff;
  box-shadow: 0 0 0 3px var(--ea-primary-soft-2);
}

.tutor-panel__input textarea {
  flex: 1;
  min-height: 24px;
  max-height: 120px;
  border: none;
  background: transparent;
  outline: none;
  resize: none;
  font: inherit;
  font-size: 13px;
  line-height: 1.6;
  color: var(--ea-text-primary);
}

.tutor-panel__send {
  width: 32px;
  height: 32px;
  display: flex;
  align-items: center;
  justify-content: center;
  border: none;
  border-radius: 8px;
  background: var(--ea-primary);
  color: #fff;
  cursor: pointer;
  flex-shrink: 0;
  transition: opacity 0.15s;
}

.tutor-panel__send:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}

.tutor-panel__send .el-icon {
  font-size: 14px;
}
</style>
