<template>
  <div
    class="reading-tutor"
    :class="{ 'is-open': modelValue }"
    data-testid="reading-tutor-panel"
  >
    <button
      v-if="!modelValue"
      type="button"
      class="reading-tutor__trigger"
      data-testid="reading-tutor-trigger"
      aria-label="打开 AI 助教"
      @click="handleOpen"
    >
      <div class="reading-tutor__trigger-avatar">
        <svg viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
          <rect width="24" height="24" rx="7" fill="url(#triggerGrad)" />
          <ellipse cx="12" cy="10" rx="5" ry="4.5" fill="#fff" opacity="0.9" />
          <circle cx="10" cy="9.5" r="1" fill="#334155" />
          <circle cx="14" cy="9.5" r="1" fill="#334155" />
          <path d="M10.25 12 Q12 13.5 13.75 12" stroke="#334155" stroke-width="0.8" fill="none" stroke-linecap="round" />
          <rect x="6" y="15.5" width="12" height="5" rx="2" fill="#fff" opacity="0.85" />
          <rect x="7.5" y="16.5" width="2.5" height="2" rx="0.8" fill="#64748b" />
          <rect x="11" y="16.5" width="4" height="2" rx="0.8" fill="#64748b" />
          <defs>
            <linearGradient id="triggerGrad" x1="0" y1="0" x2="24" y2="24" gradientUnits="userSpaceOnUse">
              <stop stop-color="#6366f1" />
              <stop offset="1" stop-color="#8b5cf6" />
            </linearGradient>
          </defs>
        </svg>
      </div>
      <span class="reading-tutor__trigger-label">AI 助教</span>
    </button>

    <section v-else class="reading-tutor__panel">
      <header class="reading-tutor__header">
        <div class="reading-tutor__title-row">
          <div class="reading-tutor__icon">
            <svg viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
              <rect width="24" height="24" rx="7" fill="url(#panelGrad)" />
              <ellipse cx="12" cy="10" rx="5" ry="4.5" fill="#fff" opacity="0.9" />
              <circle cx="10" cy="9.5" r="1" fill="#334155" />
              <circle cx="14" cy="9.5" r="1" fill="#334155" />
              <path d="M10.25 12 Q12 13.5 13.75 12" stroke="#334155" stroke-width="0.8" fill="none" stroke-linecap="round" />
              <rect x="6" y="15.5" width="12" height="5" rx="2" fill="#fff" opacity="0.85" />
              <rect x="7.5" y="16.5" width="2.5" height="2" rx="0.8" fill="#64748b" />
              <rect x="11" y="16.5" width="4" height="2" rx="0.8" fill="#64748b" />
              <defs>
                <linearGradient id="panelGrad" x1="0" y1="0" x2="24" y2="24" gradientUnits="userSpaceOnUse">
                  <stop stop-color="#6366f1" />
                  <stop offset="1" stop-color="#8b5cf6" />
                </linearGradient>
              </defs>
            </svg>
          </div>
          <div class="reading-tutor__title-group">
            <strong>AI 助教</strong>
            <span v-if="currentChapterTitle">正在阅读：{{ currentChapterTitle }}</span>
            <span v-else>有任何问题都可以问我</span>
          </div>
        </div>
        <button
          type="button"
          class="reading-tutor__close"
          aria-label="收起 AI 助教"
          data-testid="reading-tutor-close"
          @click="handleClose"
        >
          <el-icon><ArrowDown /></el-icon>
        </button>
      </header>

      <div v-if="quickQuestions.length && !messages.length" class="reading-tutor__quick">
        <p>你可以试试问：</p>
        <div class="reading-tutor__quick-list">
          <button
            v-for="(q, idx) in quickQuestions"
            :key="idx"
            type="button"
            class="reading-tutor__quick-btn"
            :disabled="sending"
            @click="sendQuickQuestion(q)"
          >
            {{ q }}
          </button>
        </div>
      </div>

      <div ref="messagesRef" class="reading-tutor__messages">
        <div v-if="!messages.length" class="reading-tutor__welcome">
          <p>👋 你好！我是你的 AI 助教。</p>
          <p>可以基于当前章节回答你的疑问。</p>
        </div>

        <div
          v-for="(msg, idx) in messages"
          :key="idx"
          class="reading-tutor__message"
          :class="`reading-tutor__message--${msg.role}`"
        >
          <p>{{ msg.content }}</p>
          <p v-if="msg.error" class="reading-tutor__error">{{ msg.error }}</p>
        </div>
      </div>

      <div class="reading-tutor__input-wrap">
        <div class="reading-tutor__input">
          <textarea
            v-model="inputText"
            placeholder="向 AI 助教提问…"
            :disabled="sending"
            rows="1"
            data-testid="reading-tutor-input"
            @keydown.enter.exact.prevent="handleSend"
          />
          <button
            type="button"
            class="reading-tutor__send"
            :disabled="!inputText.trim() || sending"
            data-testid="reading-tutor-send"
            @click="handleSend"
          >
            <el-icon><Promotion /></el-icon>
          </button>
        </div>
      </div>
    </section>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { ArrowDown, Promotion } from '@element-plus/icons-vue'
import { tutorApi, type TutorCitation } from '@/api/tutor'

const props = withDefaults(defineProps<{
  modelValue: boolean
  courseId: number
  currentChapterId?: string | null
  currentChapterTitle?: string
  contextHint?: string
}>(), {
  modelValue: false,
  currentChapterId: null,
  currentChapterTitle: '',
  contextHint: '',
})

const emit = defineEmits<{
  'update:modelValue': [value: boolean]
  open: []
  close: []
}>()

interface ChatMessage {
  role: 'user' | 'assistant'
  content: string
  error?: string
  citations?: TutorCitation[]
}

const messages = ref<ChatMessage[]>([])
const inputText = ref('')
const sending = ref(false)
const messagesRef = ref<HTMLDivElement | null>(null)
let sessionId: number | null = null

const quickQuestions = computed<string[]>(() => {
  const title = (props.currentChapterTitle || '').trim()
  if (title) {
    return [
      `用更简单的话解释「${title.slice(0, 20)}」`,
      '这部分的核心要点是什么？',
      '举个生活中的例子',
      '这个知识点容易和什么混淆？',
    ]
  }
  return [
    '这门课程整体讲什么？',
    '我应该先学哪一章？',
    '有没有学习路径建议？',
  ]
})

function handleOpen() {
  emit('update:modelValue', true)
  emit('open')
}

function handleClose() {
  emit('update:modelValue', false)
  emit('close')
}

function sendQuickQuestion(q: string) {
  inputText.value = q
  void handleSend()
}

async function handleSend() {
  const text = inputText.value.trim()
  if (!text || sending.value || !props.courseId) return

  const userMsg: ChatMessage = { role: 'user', content: text }
  const loadingMsg: ChatMessage = { role: 'assistant', content: '正在生成回答…' }
  messages.value.push(userMsg, loadingMsg)
  inputText.value = ''
  sending.value = true
  await scrollToBottom()

  try {
    const payload: Parameters<typeof tutorApi.createMessage>[1] = {
      question: text,
      client_request_id: `reading-tutor-${Date.now()}-${Math.random().toString(36).slice(2, 9)}`,
    }
    if (sessionId) payload.session_id = sessionId
    if (props.currentChapterId) {
      payload.chapter_id = props.currentChapterId
    }
    const response = await tutorApi.createMessage(props.courseId, payload)

    if ('answer' in response) {
      const r = response as { answer: { answer: string; citations?: TutorCitation[] }; session: { id: number } }
      if (r.session?.id) sessionId = r.session.id
      updateLastMessage({
        content: r.answer.answer,
        citations: r.answer.citations,
      })
    } else if ('status' in response) {
      updateLastMessage({ content: '回答已生成，请稍候刷新。' })
    }
  } catch (err) {
    updateLastMessage({
      content: '',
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
    }
  }
  void scrollToBottom()
}

async function scrollToBottom() {
  await nextTick()
  if (messagesRef.value) {
    messagesRef.value.scrollTop = messagesRef.value.scrollHeight
  }
}

watch(() => props.courseId, () => {
  messages.value = []
  sessionId = null
})
</script>

<style scoped lang="scss">
.reading-tutor {
  position: relative;
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
}

.reading-tutor__trigger {
  position: absolute;
  right: 24px;
  bottom: 24px;
  z-index: 5;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
  padding: 8px 14px 10px;
  border: none;
  border-radius: 18px;
  background: linear-gradient(135deg, #6366f1 0%, #8b5cf6 100%);
  color: #fff;
  cursor: pointer;
  box-shadow: 0 8px 24px rgba(99, 102, 241, 0.35);
  transition: transform 0.18s, box-shadow 0.18s;
}

.reading-tutor__trigger:hover {
  transform: translateY(-2px);
  box-shadow: 0 12px 28px rgba(99, 102, 241, 0.45);
}

.reading-tutor__trigger-avatar {
  width: 32px;
  height: 32px;
  border-radius: 9px;
  overflow: hidden;
  background: rgba(255, 255, 255, 0.18);
}

.reading-tutor__trigger-avatar svg {
  width: 100%;
  height: 100%;
  display: block;
}

.reading-tutor__trigger-label {
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.5px;
}

.reading-tutor__panel {
  display: flex;
  flex-direction: column;
  height: 320px;
  min-height: 0;
  margin-top: 12px;
  background: #fff;
  border: 1px solid var(--ea-border);
  border-radius: 12px;
  box-shadow: 0 -2px 12px rgba(15, 23, 42, 0.06);
  overflow: hidden;
  animation: reading-tutor-slide-up 0.22s ease;
}

@keyframes reading-tutor-slide-up {
  from { opacity: 0; transform: translateY(8px); }
  to { opacity: 1; transform: translateY(0); }
}

.reading-tutor__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-shrink: 0;
  padding: 12px 18px;
  border-bottom: 1px solid var(--ea-border-light);
  background: linear-gradient(135deg, #f8fafc 0%, #eef2ff 100%);
}

.reading-tutor__title-row {
  display: flex;
  align-items: center;
  gap: 12px;
}

.reading-tutor__icon {
  width: 32px;
  height: 32px;
  border-radius: 9px;
  overflow: hidden;
  flex-shrink: 0;
}

.reading-tutor__icon svg {
  width: 100%;
  height: 100%;
  display: block;
}

.reading-tutor__title-group {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.reading-tutor__title-group strong {
  font-size: 14px;
  font-weight: 650;
  color: var(--ea-text-primary);
}

.reading-tutor__title-group span {
  font-size: 12px;
  color: var(--ea-text-secondary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  max-width: 360px;
}

.reading-tutor__close {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  border: none;
  background: transparent;
  color: var(--ea-text-secondary);
  border-radius: 6px;
  cursor: pointer;
  transition: background 0.15s;
}

.reading-tutor__close:hover {
  background: var(--ea-border-light);
  color: var(--ea-text-primary);
}

.reading-tutor__quick {
  flex-shrink: 0;
  padding: 10px 18px 6px;
  border-bottom: 1px dashed var(--ea-border-light);
  background: #fafbff;
}

.reading-tutor__quick p {
  margin: 0 0 6px;
  font-size: 12px;
  color: var(--ea-text-secondary);
}

.reading-tutor__quick-list {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.reading-tutor__quick-btn {
  padding: 5px 10px;
  font-size: 12px;
  color: var(--ea-primary);
  background: #fff;
  border: 1px solid var(--ea-primary-soft-2);
  border-radius: 14px;
  cursor: pointer;
  transition: background 0.15s, transform 0.15s;
}

.reading-tutor__quick-btn:hover:not(:disabled) {
  background: var(--ea-primary-soft-2);
  transform: translateY(-1px);
}

.reading-tutor__quick-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.reading-tutor__messages {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 12px 18px;
  background: #fcfcfd;
  scrollbar-width: thin;
  scrollbar-color: var(--ea-border) transparent;
}

.reading-tutor__messages::-webkit-scrollbar {
  width: 6px;
}

.reading-tutor__messages::-webkit-scrollbar-thumb {
  background: var(--ea-border);
  border-radius: 3px;
}

.reading-tutor__welcome {
  margin: 12px 0;
  color: var(--ea-text-secondary);
  font-size: 13px;
  line-height: 1.7;
  text-align: center;
}

.reading-tutor__welcome p {
  margin: 0;
}

.reading-tutor__message {
  margin-bottom: 8px;
  padding: 8px 12px;
  border-radius: 10px;
  font-size: 13px;
  line-height: 1.6;
  max-width: 90%;
}

.reading-tutor__message--user {
  margin-left: auto;
  background: var(--ea-primary);
  color: #fff;
}

.reading-tutor__message--assistant {
  background: #fff;
  color: var(--ea-text-primary);
  border: 1px solid var(--ea-border-light);
}

.reading-tutor__message p {
  margin: 0;
  white-space: pre-wrap;
  word-break: break-word;
}

.reading-tutor__error {
  color: #b42318 !important;
}

.reading-tutor__input-wrap {
  flex-shrink: 0;
  padding: 10px 14px;
  border-top: 1px solid var(--ea-border-light);
  background: #fff;
}

.reading-tutor__input {
  display: flex;
  align-items: flex-end;
  gap: 8px;
  border: 1px solid var(--ea-border);
  border-radius: 10px;
  padding: 6px 8px;
  background: #fff;
  transition: border-color 0.15s, box-shadow 0.15s;
}

.reading-tutor__input:focus-within {
  border-color: var(--ea-primary);
  box-shadow: 0 0 0 3px var(--ea-primary-soft-2);
}

.reading-tutor__input textarea {
  flex: 1;
  border: none;
  background: transparent;
  resize: none;
  outline: none;
  font: inherit;
  font-size: 13px;
  line-height: 1.5;
  color: var(--ea-text-primary);
  max-height: 80px;
  min-height: 22px;
}

.reading-tutor__send {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 30px;
  height: 30px;
  border: none;
  background: var(--ea-primary);
  color: #fff;
  border-radius: 8px;
  cursor: pointer;
  transition: background 0.15s, opacity 0.15s;
  flex-shrink: 0;
}

.reading-tutor__send:disabled {
  background: var(--ea-border);
  cursor: not-allowed;
  opacity: 0.6;
}
</style>
