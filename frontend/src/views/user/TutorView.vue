<template>
  <div class="tutor-page">
    <PageHeader title="课程 AI 助教" subtitle="回答仅展示当前课程可验证的知识依据；知识不足或不支持的问题会明确说明。">
      <template #actions><ActionButton type="ghost" :icon="Back" @click="backToCourse">返回课程</ActionButton></template>
    </PageHeader>

    <ContentCard v-if="errorMessage && !pageLoading">
      <EmptyState compact title="AI 助教加载失败" :description="errorMessage">
        <template #action><ActionButton @click="loadPage">重新加载</ActionButton></template>
      </EmptyState>
    </ContentCard>

    <div v-else class="tutor-layout">
      <aside><ContentCard><TutorSessionList :sessions="sessions" :active-id="activeSessionId" :loading="sessionsLoading" @create="newSession" @select="selectSession" @remove="confirmDeleteSession" /></ContentCard></aside>
      <main>
        <ContentCard class="tutor-dialog">
          <template #header><div class="tutor-dialog__header"><h2>{{ activeSession ? activeSession.title : '新建对话' }}</h2><span v-if="contextLabel">当前上下文：{{ contextLabel }}</span></div></template>
          <TutorConversation :messages="messages" :loading="messagesLoading || pageLoading" />
          <div v-if="sendError" class="tutor-error" role="alert">
            <span>{{ sendError }}</span>
            <button v-if="lastQuestion && !sending" type="button" @click="retryLastQuestion">重新发送上一问题</button>
          </div>
          <p v-if="pendingRequestId" class="tutor-pending" role="status">正在等待服务端处理，请勿重复发送同一请求。</p>
          <TutorComposer :disabled="pageLoading" :sending="sending" @send="sendQuestion" />
        </ContentCard>
      </main>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Back } from '@element-plus/icons-vue'
import { ActionButton, ContentCard, EmptyState, PageHeader } from '@/components/common'
import { TutorComposer, TutorConversation, TutorSessionList } from '@/components/tutor'
import { tutorApi, type TutorMessage, type TutorRunningResponse, type TutorSession } from '@/api/tutor'
import { ApiRequestError } from '@/api/request'

const route = useRoute()
const router = useRouter()
const courseId = computed(() => Number(route.params.courseId))
const sessions = ref<TutorSession[]>([])
const activeSession = ref<TutorSession | null>(null)
const messages = ref<TutorMessage[]>([])
const pageLoading = ref(false)
const sessionsLoading = ref(false)
const messagesLoading = ref(false)
const sending = ref(false)
const errorMessage = ref('')
const sendError = ref('')
const lastQuestion = ref('')
const pendingRequestId = ref<number | null>(null)
const announcedSeedMessages = new Set<number>()
let pollTimer: ReturnType<typeof setTimeout> | null = null
let loadSequence = 0

const activeSessionId = computed(() => activeSession.value?.id ?? null)
const contextLabel = computed(() => {
  const chapterId = stringQuery('chapter_id')
  const slideNo = positiveQuery('slide_no')
  const slideId = stringQuery('slide_id')
  const parts = [chapterId ? `章节 ${chapterId}` : '', slideNo ? `第 ${slideNo} 页` : '', slideId ? `页标识 ${slideId}` : ''].filter(Boolean)
  return parts.join(' · ')
})

onMounted(() => void loadPage())
watch(courseId, () => void loadPage())
onBeforeUnmount(clearPoll)

async function loadPage() {
  clearPoll()
  const sequence = ++loadSequence
  errorMessage.value = ''
  messages.value = []
  activeSession.value = null
  if (!Number.isInteger(courseId.value) || courseId.value <= 0) {
    errorMessage.value = '课程参数无效，请从课程页面重新进入。'
    return
  }
  pageLoading.value = true
  try {
    await loadSessions(sequence)
    if (sessions.value.length) await selectSession(sessions.value[0].id, sequence)
  } catch (error) {
    if (sequence === loadSequence) errorMessage.value = messageOf(error, 'AI 助教加载失败，请稍后重试。')
  } finally {
    if (sequence === loadSequence) pageLoading.value = false
  }
}

async function loadSessions(sequence = loadSequence) {
  sessionsLoading.value = true
  try {
    const result = await tutorApi.getSessions(courseId.value)
    if (sequence !== loadSequence) return
    sessions.value = result.items
  } finally {
    if (sequence === loadSequence) sessionsLoading.value = false
  }
}

async function selectSession(sessionId: number, sequence = loadSequence) {
  clearPoll()
  messagesLoading.value = true
  sendError.value = ''
  try {
    const detail = await tutorApi.getSession(sessionId)
    if (sequence !== loadSequence) return
    activeSession.value = detail.session
    messages.value = detail.messages.items
    announceSeedMessages(detail.messages.items)
  } catch (error) {
    if (sequence === loadSequence) sendError.value = messageOf(error, '对话记录加载失败。')
  } finally {
    if (sequence === loadSequence) messagesLoading.value = false
  }
}

function newSession() {
  clearPoll()
  activeSession.value = null
  messages.value = []
  sendError.value = ''
  pendingRequestId.value = null
}

async function confirmDeleteSession(session: TutorSession) {
  try {
    await ElMessageBox.confirm('删除后服务端会清除该会话内容，且不能恢复。是否继续？', '删除对话', { confirmButtonText: '删除', cancelButtonText: '取消', type: 'warning' })
  } catch { return }
  try {
    await tutorApi.deleteSession(session.id)
    sessions.value = sessions.value.filter((item) => item.id !== session.id)
    if (activeSession.value?.id === session.id) newSession()
    ElMessage.success('对话已删除')
  } catch (error) {
    ElMessage.error(messageOf(error, '删除对话失败，请稍后重试。'))
  }
}

async function sendQuestion(question: string) {
  if (sending.value || !Number.isInteger(courseId.value) || courseId.value <= 0) return
  clearPoll()
  sending.value = true
  sendError.value = ''
  lastQuestion.value = question
  try {
    const result = await tutorApi.createMessage(courseId.value, {
      session_id: activeSession.value?.id,
      question,
      chapter_id: stringQuery('chapter_id') || undefined,
      slide_no: positiveQuery('slide_no') || undefined,
      slide_id: stringQuery('slide_id') || undefined,
      client_request_id: createRequestId(),
    })
    if (isRunningResponse(result)) {
      pendingRequestId.value = result.request_id
      schedulePoll(result.request_id, result.retry_after_seconds)
      return
    }
    activeSession.value = result.session
    messages.value = [...messages.value, result.user_message, result.assistant_message]
    announceSeedMessages([result.assistant_message])
    await loadSessions()
  } catch (error) {
    sendError.value = messageOf(error, '发送失败，请使用新的请求重试。')
  } finally {
    sending.value = false
  }
}

function retryLastQuestion() {
  if (lastQuestion.value) void sendQuestion(lastQuestion.value)
}

function schedulePoll(requestId: number, waitSeconds: number) {
  clearPoll()
  pollTimer = setTimeout(() => void pollRequest(requestId), Math.max(1, waitSeconds) * 1000)
}

async function pollRequest(requestId: number) {
  try {
    const request = await tutorApi.getRequest(requestId)
    if (request.status === 'reserved' || request.status === 'running') {
      schedulePoll(requestId, 2)
      return
    }
    pendingRequestId.value = null
    if (request.session_id) {
      await selectSession(request.session_id)
      await loadSessions()
    }
    if (request.status !== 'success') sendError.value = request.error_code || '请求未完成，请使用新的请求重试。'
  } catch (error) {
    pendingRequestId.value = null
    sendError.value = messageOf(error, '轮询请求状态失败，请刷新后查看对话记录。')
  }
}

function clearPoll() { if (pollTimer) { clearTimeout(pollTimer); pollTimer = null } }
function announceSeedMessages(items: TutorMessage[]) {
  for (const item of items) {
    const notice = item.answer?.seed_notice
    if (!notice || announcedSeedMessages.has(item.id)) continue
    announcedSeedMessages.add(item.id)
    void ElMessageBox.alert(notice, 'Seed 数据提示', { type: 'warning', confirmButtonText: '我知道了' })
  }
}
function stringQuery(name: string) { const value = route.query[name]; return typeof value === 'string' && value.trim() ? value.trim() : '' }
function positiveQuery(name: string) { const value = Number(stringQuery(name)); return Number.isInteger(value) && value > 0 ? value : 0 }
function createRequestId() { return globalThis.crypto?.randomUUID?.() ?? `tutor-${Date.now()}-${Math.random().toString(36).slice(2)}` }
function isRunningResponse(value: unknown): value is TutorRunningResponse { return Boolean(value && typeof value === 'object' && 'request_id' in value) }
function messageOf(error: unknown, fallback: string) { return error instanceof ApiRequestError || error instanceof Error ? error.message : fallback }
function backToCourse() { router.push(`/courses/${courseId.value}`) }
</script>

<style scoped>
.tutor-page { min-height: calc(100vh - 72px); padding: 28px clamp(20px, 4vw, 64px) 48px; background: var(--user-page-gradient); }
.tutor-layout { display: grid; grid-template-columns: minmax(230px, 0.36fr) minmax(0, 1fr); gap: 18px; }
.tutor-dialog :deep(.content-card-body) { display: grid; gap: 16px; }
.tutor-dialog__header { display: flex; flex-wrap: wrap; align-items: baseline; justify-content: space-between; gap: 8px 20px; }
.tutor-dialog__header h2 { margin: 0; color: #183c68; font-size: 19px; }
.tutor-dialog__header span { color: #728198; font-size: 13px; }
.tutor-error, .tutor-pending { margin: 0; padding: 10px 12px; border-radius: 9px; font-size: 13px; }
.tutor-error { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; color: #9b1c1c; background: #fef2f2; }
.tutor-error button { border: 0; border-radius: 6px; padding: 5px 8px; color: #8a1717; background: #fee2e2; cursor: pointer; }
.tutor-pending { color: #1d4e89; background: #eff6ff; }
@media (max-width: 900px) { .tutor-layout { grid-template-columns: 1fr; } }
</style>
