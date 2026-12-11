<template>
  <div class="course-tools-page">
    <PageHeader
      title="课程扩展工具"
      subtitle="导出、项目式练习和课程证据研究均由服务端权限、数据范围与证据合同约束。"
    >
      <template #actions>
        <ActionButton type="ghost" :icon="Back" @click="backToCourse">
          返回课程
        </ActionButton>
      </template>
    </PageHeader>

    <ContentCard v-if="courseInvalid" class="tools-invalid-card">
      <EmptyState
        compact
        title="课程参数无效"
        description="请从课程详情页重新进入扩展工具。"
      >
        <template #action>
          <ActionButton type="primary" @click="backToCourse">返回课程</ActionButton>
        </template>
      </EmptyState>
    </ContentCard>

    <template v-else>
      <section class="tools-context" aria-label="工具运行边界">
        <div class="tools-context__accent" aria-hidden="true">14</div>
        <div>
          <span class="tools-context__eyebrow">受控学习工作台</span>
          <h2>把课程内容带到可验证的下一步</h2>
          <p>
            当前数据范围：<strong>{{ scopeLabel }}</strong>。范围由服务端返回的活动 PBL 模板决定；
            本页不会创建 Provider truth、掌握度真值或未经验证的引用。
          </p>
        </div>
      </section>
      <p
        v-if="!hasActiveScope && !pblLoading && !pblLoadError"
        class="tool-result tool-result--error"
        data-testid="course-tools-scope-unavailable"
        role="status"
      >
        当前课程没有可供导出或研究笔记使用的服务端数据范围。请先等待课程属主配置活动 PBL 模板；本页不会默认使用 demo。
      </p>

      <div class="tools-grid">
        <ContentCard class="tool-card tool-card--export">
          <template #header>
            <div class="tool-card__heading">
              <div>
                <span class="tool-card__eyebrow">课程交付物</span>
                <h2>导出课程</h2>
              </div>
              <StatusTag label="按需生成" type="info" size="sm" />
            </div>
          </template>

          <p class="tool-card__description">
            仅在你点击后才请求服务端生成。产物下载仍需登录，并在下载前再次校验属主、范围、有效期与校验和。
          </p>
          <div class="tool-action-row">
            <ActionButton
              data-testid="export-pptx"
              type="primary"
              :icon="Document"
              :loading="exportJobs.pptx.loading"
              :disabled="!hasActiveScope || exportJobs.pptx.loading"
              @click="requestExport('pptx')"
            >
              生成 PPTX
            </ActionButton>
            <ActionButton
              data-testid="export-offline"
              type="ghost"
              :icon="Download"
              :loading="exportJobs.offline.loading"
              :disabled="!hasActiveScope || exportJobs.offline.loading"
              @click="requestExport('offline')"
            >
              生成离线课件
            </ActionButton>
          </div>
          <template v-for="kind in exportKinds" :key="kind">
            <div
              v-if="exportJobs[kind].artifact || exportJobs[kind].error"
              class="tool-result"
              :class="{ 'tool-result--error': exportJobs[kind].error }"
              data-testid="export-result"
            >
              <template v-if="exportJobs[kind].artifact">
                <div>
                  <strong>{{ exportLabel(kind) }}已生成</strong>
                  <span>状态：{{ exportJobs[kind].artifact?.status }} · 来源：{{ exportJobs[kind].artifact?.provider }}</span>
                </div>
                <ActionButton
                  type="ghost"
                  size="sm"
                  :loading="exportJobs[kind].downloading"
                  @click="downloadExport(kind)"
                >
                  认证下载
                </ActionButton>
              </template>
              <p v-else-if="exportJobs[kind].error" role="alert">
                {{ exportJobs[kind].error }}
              </p>
            </div>
          </template>
          <p v-if="downloadMessage" class="tool-status" role="status">{{ downloadMessage }}</p>
        </ContentCard>

        <ContentCard class="tool-card tool-card--pbl">
          <template #header>
            <div class="tool-card__heading">
              <div>
                <span class="tool-card__eyebrow">项目式学习</span>
                <h2>PBL 实践工作台</h2>
              </div>
              <StatusTag :label="pblStatusLabel" :type="pblStatusType" size="sm" />
            </div>
          </template>

          <p class="tool-card__description">
            模板规则由服务端公开，提交内容会再次经过白名单与规则校验。规则分数不是掌握度真值。
          </p>
          <p v-if="pblLoadError" class="tool-result tool-result--error" role="alert">{{ pblLoadError }}</p>

          <template v-else-if="templates.length">
            <label class="tool-field">
              <span>活动模板</span>
              <select v-model.number="selectedTemplateId" data-testid="pbl-template-select">
                <option v-for="item in templates" :key="item.template_id" :value="item.template_id">
                  {{ item.title }} · {{ item.ruleset_version }}
                </option>
              </select>
            </label>

            <div v-if="selectedTemplate" class="pbl-template-contract">
              <div class="pbl-template-contract__meta">
                <span>允许工具：{{ selectedTemplate.tool_whitelist.join('、') }}</span>
                <span>数据范围：{{ scopeLabel }}</span>
              </div>
              <details open>
                <summary>里程碑与合法提交结构</summary>
                <ol class="pbl-milestones">
                  <li v-for="milestone in selectedTemplate.milestone_schema" :key="milestone.milestone">
                    <strong>{{ milestone.title }}</strong>
                    <ul>
                      <li v-for="task in milestone.microtasks" :key="task.key">
                        <span>{{ task.title }}（{{ task.max_score }} 分）</span>
                        <code>{{ task.expected_keys.join(', ') }}</code>
                      </li>
                    </ul>
                  </li>
                </ol>
              </details>
            </div>

            <div class="tool-action-row">
              <ActionButton
                data-testid="pbl-start"
                type="primary"
                :icon="Connection"
                :loading="pblStarting"
                :disabled="pblStarting || Boolean(pblSession)"
                @click="startSession"
              >
                {{ pblSession ? 'PBL 会话已启动' : '启动 PBL 会话' }}
              </ActionButton>
              <ActionButton
                type="ghost"
                :icon="Plus"
                :loading="pblSeeding"
                :disabled="pblSeeding"
                @click="seedTemplate"
              >
                初始化模板（仅课程属主）
              </ActionButton>
            </div>

            <template v-if="pblSession && selectedMicrotask">
              <div class="pbl-session-header">
                <span>会话 {{ pblSession.session_uuid }}</span>
                <StatusTag :label="pblSession.status" type="info" size="sm" />
              </div>
              <label class="tool-field">
                <span>当前微任务</span>
                <select v-model="selectedMicrotaskKey">
                  <option v-for="task in templateMicrotasks" :key="task.key" :value="task.key">
                    {{ task.title }} · 合法键：{{ task.expected_keys.join(', ') }}
                  </option>
                </select>
              </label>
              <label class="tool-field">
                <span>提交 JSON（只能使用当前微任务声明的键）</span>
                <textarea v-model="pblPayloadText" data-testid="pbl-payload" rows="6" spellcheck="false" />
              </label>
              <div class="tool-action-row">
                <ActionButton
                  data-testid="pbl-submit"
                  type="secondary"
                  :loading="pblSubmitting"
                  :disabled="pblSubmitting"
                  @click="submitPbl"
                >
                  提交并规则评估
                </ActionButton>
              </div>
            </template>

            <p v-if="pblMessage" class="tool-status" :class="{ 'tool-status--error': pblMessageError }" role="status">
              {{ pblMessage }}
            </p>
            <ul v-if="pblSession?.submissions.length" class="pbl-submissions">
              <li v-for="submission in pblSession.submissions" :key="submission.microtask_key">
                <span>{{ submission.microtask_key }}</span>
                <strong>{{ submission.score ?? '—' }} / {{ submission.max_score ?? '—' }}</strong>
                <small>{{ submission.passed ? '规则评估通过' : '规则评估未通过或待评估' }}</small>
              </li>
            </ul>
          </template>

          <EmptyState
            v-else-if="!pblLoading"
            compact
            title="当前课程尚无活动 PBL 模板"
            description="课程属主可在此初始化受控模板；其他学习者不能绕过服务端权限创建模板。"
          >
            <template #action>
              <ActionButton type="ghost" :loading="pblSeeding" @click="seedTemplate">初始化模板</ActionButton>
            </template>
          </EmptyState>
          <p v-else class="tool-status">正在读取服务端 PBL 模板…</p>
        </ContentCard>

        <ContentCard class="tool-card tool-card--storm">
          <template #header>
            <div class="tool-card__heading">
              <div>
                <span class="tool-card__eyebrow">课程证据研究</span>
                <h2>STORM 研究笔记</h2>
              </div>
              <StatusTag label="仅服务端证据" type="warning" size="sm" />
            </div>
          </template>

          <p class="tool-card__description">
            研究笔记只能引用当前课程显式绑定、已验证的知识库索引。无证据时会返回“知识不足”，而非编造结论。
          </p>
          <label class="tool-field">
            <span>研究主题</span>
            <input
              v-model.trim="stormTopic"
              data-testid="storm-topic"
              type="text"
              maxlength="200"
              placeholder="例如：RAG 检索流程的关键步骤"
            >
          </label>
          <div class="tool-action-row">
            <ActionButton
              data-testid="storm-submit"
              type="primary"
              :icon="Connection"
              :loading="stormLoading"
              :disabled="!hasActiveScope || stormLoading || stormTopic.length < 2"
              @click="runStorm"
            >
              生成受证据约束的笔记
            </ActionButton>
          </div>
          <p v-if="stormError" class="tool-result tool-result--error" role="alert">{{ stormError }}</p>

          <section v-if="stormResult" class="storm-result" aria-live="polite">
            <div class="storm-result__status">
              <StatusTag
                :label="stormResult.note.knowledge_insufficient ? '知识不足' : '已验证课程证据'"
                :type="stormResult.note.knowledge_insufficient ? 'warning' : 'success'"
              />
              <span>运行形态：{{ stormResult.note.execution_mode }} · 调用数：{{ stormResult.note.provider_calls }}</span>
            </div>
            <p v-if="stormResult.note.knowledge_insufficient" class="storm-result__insufficient">
              未检索到可验证的课程证据。本结果不能作为事实结论或学习掌握度依据。
            </p>
            <article v-for="section in stormResult.note.sections" :key="`${section.viewpoint}-${section.heading}`" class="storm-section">
              <h3>{{ section.heading }}</h3>
              <ul>
                <li v-for="point in section.key_points" :key="point">{{ point }}</li>
              </ul>
              <ul v-if="section.chunk_refs.length" class="storm-citations" aria-label="canonical 证据引用">
                <li v-for="reference in section.chunk_refs" :key="`${reference.canonical_chunk_id}-${reference.content_sha256}`">
                  canonical chunk #{{ reference.canonical_chunk_id }} · 文档版本 {{ reference.document_version_id }} · {{ reference.content_sha256.slice(0, 12) }}…
                </li>
              </ul>
            </article>
          </section>
        </ContentCard>
      </div>

      <p class="tools-footnote">
        语音讲解需要单独、可撤回的同意事件；本页不会自动请求同意，也不会在后台触发 TTS。
      </p>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Back, Connection, Document, Download, Plus } from '@element-plus/icons-vue'
import {
  ActionButton,
  ContentCard,
  EmptyState,
  PageHeader,
  StatusTag,
} from '@/components/common'
import {
  createStormNote,
  downloadStage14Artifact,
  getPblSession,
  getPblTemplates,
  requestCourseExport,
  seedPblTemplate,
  startPblSession,
  submitPblSubmission,
  type CourseExportKind,
  type ExportArtifactResult,
  type PblMicrotask,
  type PblSessionDetail,
  type PblSubmissionPayload,
  type PblTemplate,
  type Stage14DataScope,
  type StormNoteResult,
} from '@/api/stage14'
import { ApiRequestError } from '@/api/request'
import { toUserMessage } from '@/utils/api-error'
import type { StatusType } from '@/types/common'

type ExportJob = {
  loading: boolean
  downloading: boolean
  artifact: ExportArtifactResult | null
  error: string
}

const route = useRoute()
const router = useRouter()
const courseId = computed(() => Number(route.params.courseId))
const courseInvalid = computed(() => !Number.isInteger(courseId.value) || courseId.value <= 0)

const templates = ref<PblTemplate[]>([])
const selectedTemplateId = ref<number | null>(null)
const pblLoading = ref(false)
const pblLoadError = ref('')
const pblSeeding = ref(false)
const pblStarting = ref(false)
const pblSubmitting = ref(false)
const pblSession = ref<PblSessionDetail | null>(null)
const selectedMicrotaskKey = ref('')
const pblPayloadText = ref('')
const pblMessage = ref('')
const pblMessageError = ref(false)

const stormTopic = ref('')
const stormLoading = ref(false)
const stormError = ref('')
const stormResult = ref<StormNoteResult | null>(null)
const downloadMessage = ref('')

const exportKinds: CourseExportKind[] = ['pptx', 'offline']
const exportJobs = reactive<Record<CourseExportKind, ExportJob>>({
  pptx: { loading: false, downloading: false, artifact: null, error: '' },
  offline: { loading: false, downloading: false, artifact: null, error: '' },
})

const selectedTemplate = computed(() => (
  templates.value.find((item) => item.template_id === selectedTemplateId.value) ?? null
))
const templateMicrotasks = computed<PblMicrotask[]>(() => (
  selectedTemplate.value?.milestone_schema.flatMap((milestone) => milestone.microtasks) ?? []
))
const selectedMicrotask = computed(() => (
  templateMicrotasks.value.find((task) => task.key === selectedMicrotaskKey.value) ?? null
))
const activeScope = computed<Stage14DataScope | null>(() => selectedTemplate.value?.data_scope ?? null)
const hasActiveScope = computed(() => activeScope.value !== null)
const scopeLabel = computed(() => {
  if (!activeScope.value) return '未配置（等待服务端模板）'
  return {
    demo: 'Demo 演示范围',
    formal: '正式范围',
    test: '测试范围',
  }[activeScope.value]
})
const pblStatusLabel = computed(() => {
  if (pblLoading.value) return '读取中'
  if (pblLoadError.value) return '不可用'
  if (pblSession.value) return pblSession.value.status
  return templates.value.length ? '可启动' : '未配置'
})
const pblStatusType = computed<StatusType>(() => {
  if (pblLoadError.value) return 'danger'
  if (pblSession.value?.status === 'completed') return 'success'
  if (pblSession.value) return 'info'
  return templates.value.length ? 'warning' : 'default'
})

watch(
  courseId,
  () => {
    void loadTemplates()
  },
  { immediate: true },
)

watch(selectedTemplate, (template) => {
  const tasks = template?.milestone_schema.flatMap((milestone) => milestone.microtasks) ?? []
  selectedMicrotaskKey.value = tasks[0]?.key ?? ''
  pblPayloadText.value = tasks[0] ? JSON.stringify(defaultPayload(tasks[0]), null, 2) : ''
  pblSession.value = null
  pblMessage.value = ''
})

watch(selectedMicrotask, (task) => {
  if (task) pblPayloadText.value = JSON.stringify(defaultPayload(task), null, 2)
})

async function loadTemplates() {
  templates.value = []
  selectedTemplateId.value = null
  pblLoadError.value = ''
  pblSession.value = null
  pblMessage.value = ''
  if (courseInvalid.value) return
  pblLoading.value = true
  try {
    const result = await getPblTemplates(courseId.value)
    templates.value = result.items
    selectedTemplateId.value = result.items[0]?.template_id ?? null
  } catch (error) {
    pblLoadError.value = actionErrorMessage(error, '读取 PBL 模板失败。')
  } finally {
    pblLoading.value = false
  }
}

async function seedTemplate() {
  if (courseInvalid.value || pblSeeding.value) return
  pblSeeding.value = true
  pblMessage.value = ''
  try {
    const result = await seedPblTemplate(courseId.value)
    await loadTemplates()
    selectedTemplateId.value = result.template.template_id
    pblMessage.value = '模板已由服务端初始化；请确认其规则后再启动会话。'
    pblMessageError.value = false
  } catch (error) {
    pblMessage.value = actionErrorMessage(error, '初始化模板失败。')
    pblMessageError.value = true
  } finally {
    pblSeeding.value = false
  }
}

async function startSession() {
  if (!selectedTemplate.value || pblStarting.value) return
  pblStarting.value = true
  pblMessage.value = ''
  try {
    const started = await startPblSession(selectedTemplate.value.template_id)
    pblSession.value = await getPblSession(started.session_uuid)
    pblMessage.value = 'PBL 会话已启动。请按模板中的合法键提交学习产物。'
    pblMessageError.value = false
  } catch (error) {
    pblMessage.value = actionErrorMessage(error, '启动 PBL 会话失败。')
    pblMessageError.value = true
  } finally {
    pblStarting.value = false
  }
}

async function submitPbl() {
  if (!pblSession.value || !selectedMicrotask.value || pblSubmitting.value) return
  pblMessage.value = ''
  let payload: PblSubmissionPayload
  try {
    payload = parsePblPayload(pblPayloadText.value, selectedMicrotask.value)
  } catch (error) {
    pblMessage.value = error instanceof Error ? error.message : 'PBL 提交格式无效。'
    pblMessageError.value = true
    return
  }
  pblSubmitting.value = true
  try {
    const result = await submitPblSubmission(
      pblSession.value.session_uuid,
      selectedMicrotask.value.key,
      payload,
    )
    pblSession.value = await getPblSession(pblSession.value.session_uuid)
    pblMessage.value = `规则评估已完成：${result.score} / ${result.max_score}（${result.passed ? '通过' : '未通过'}）。该结果不等同于掌握度真值。`
    pblMessageError.value = false
  } catch (error) {
    pblMessage.value = actionErrorMessage(error, 'PBL 提交失败。')
    pblMessageError.value = true
  } finally {
    pblSubmitting.value = false
  }
}

async function requestExport(kind: CourseExportKind) {
  if (courseInvalid.value || exportJobs[kind].loading) return
  const job = exportJobs[kind]
  const scope = activeScope.value
  if (!scope) {
    job.artifact = null
    job.error = '当前课程没有服务端确认的数据范围，无法请求导出。'
    return
  }
  job.loading = true
  job.error = ''
  job.artifact = null
  try {
    job.artifact = await requestCourseExport(courseId.value, kind, scope)
  } catch (error) {
    job.error = actionErrorMessage(error, `${exportLabel(kind)}导出失败。`)
  } finally {
    job.loading = false
  }
}

async function downloadExport(kind: CourseExportKind) {
  const job = exportJobs[kind]
  if (!job.artifact || job.downloading) return
  job.downloading = true
  downloadMessage.value = ''
  try {
    const download = await downloadStage14Artifact(job.artifact.download_url)
    const url = URL.createObjectURL(download.blob)
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = download.filename || `eduagent-course-${courseId.value}.${kind === 'pptx' ? 'pptx' : 'html'}`
    anchor.style.display = 'none'
    document.body.appendChild(anchor)
    anchor.click()
    anchor.remove()
    URL.revokeObjectURL(url)
    downloadMessage.value = '下载已开始；服务端已在下载前完成产物完整性与权限复核。'
  } catch (error) {
    job.error = actionErrorMessage(error, '下载失败，产物可能已过期、撤回或不再可访问。')
  } finally {
    job.downloading = false
  }
}

async function runStorm() {
  if (courseInvalid.value || stormLoading.value || stormTopic.value.trim().length < 2) return
  const scope = activeScope.value
  if (!scope) {
    stormError.value = '当前课程没有服务端确认的数据范围，无法生成研究笔记。'
    return
  }
  stormLoading.value = true
  stormError.value = ''
  stormResult.value = null
  try {
    stormResult.value = await createStormNote({
      course_id: courseId.value,
      topic: stormTopic.value.trim(),
      data_scope: scope,
    })
  } catch (error) {
    stormError.value = actionErrorMessage(error, '生成 STORM 研究笔记失败。')
  } finally {
    stormLoading.value = false
  }
}

function defaultPayload(task: PblMicrotask): PblSubmissionPayload {
  return Object.fromEntries(task.expected_keys.map((key) => [key, exampleValueFor(key)]))
}

function exampleValueFor(key: string) {
  if (key === 'components' || key === 'citations') return ['请填写一项可核验内容']
  if (key === 'verified' || key === 'checked') return false
  return '请填写你的学习产物'
}

function parsePblPayload(raw: string, task: PblMicrotask): PblSubmissionPayload {
  let parsed: unknown
  try {
    parsed = JSON.parse(raw)
  } catch {
    throw new Error('提交内容必须是合法 JSON 对象。')
  }
  if (!isPlainObject(parsed)) throw new Error('提交内容必须是 JSON 对象。')
  const allowed = new Set(task.expected_keys)
  const safePayload: PblSubmissionPayload = {}
  for (const [key, value] of Object.entries(parsed)) {
    if (!allowed.has(key)) {
      throw new Error(`仅允许当前微任务声明的键：${task.expected_keys.join('、')}。`)
    }
    if (!isPblPayloadValue(value)) {
      throw new Error(`键 ${key} 的值类型不受支持；请使用字符串、布尔值、数字或字符串数组。`)
    }
    safePayload[key] = value
  }
  return safePayload
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function isPblPayloadValue(value: unknown): value is PblSubmissionPayload[string] {
  return typeof value === 'string'
    || typeof value === 'boolean'
    || (typeof value === 'number' && Number.isFinite(value))
    || (Array.isArray(value) && value.every((item) => typeof item === 'string'))
}

function actionErrorMessage(error: unknown, fallback: string): string {
  if (error instanceof ApiRequestError) {
    if (error.message.includes('feature_disabled') || error.status === 400) {
      return `功能当前不可用：${error.message}`
    }
  }
  return toUserMessage(error, fallback)
}

function exportLabel(kind: CourseExportKind): string {
  return kind === 'pptx' ? 'PPTX' : '离线课件'
}

function backToCourse() {
  router.push(`/courses/${courseId.value}`)
}
</script>

<style scoped lang="scss">
.course-tools-page {
  display: flex;
  flex-direction: column;
  gap: var(--space-md);
}

.tools-context {
  display: grid;
  grid-template-columns: 76px minmax(0, 1fr);
  gap: var(--space-md);
  align-items: center;
  padding: clamp(18px, 3vw, 30px);
  overflow: hidden;
  border: 1px solid rgba(30, 120, 255, 0.2);
  border-radius: var(--radius-md);
  background:
    radial-gradient(circle at 86% 8%, rgba(102, 188, 255, 0.26), transparent 34%),
    linear-gradient(125deg, #f7fbff, #eef7ff 56%, #fafdff);
}

.tools-context__accent {
  display: grid;
  width: 76px;
  height: 76px;
  place-items: center;
  border-radius: 20px 20px 20px 3px;
  color: #fff;
  background: linear-gradient(145deg, #0b5fbd, #1e78ff);
  box-shadow: 0 14px 26px rgba(30, 120, 255, 0.22);
  font-family: Georgia, 'Times New Roman', serif;
  font-size: 30px;
  font-weight: 700;
}

.tools-context__eyebrow,
.tool-card__eyebrow {
  display: block;
  margin-bottom: 4px;
  color: #3973a8;
  font-size: 12px;
  font-weight: 700;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.tools-context h2,
.tool-card__heading h2 {
  margin: 0;
  color: var(--text-primary);
}

.tools-context h2 { font-size: 23px; }
.tools-context p { margin: 8px 0 0; color: var(--text-secondary); line-height: 1.75; }

.tools-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--space-md);
}

.tool-card { min-width: 0; }
.tool-card--storm { grid-column: 1 / -1; }

.tool-card :deep(.content-card-body) {
  display: grid;
  gap: var(--space-md);
}

.tool-card__heading,
.tool-action-row,
.storm-result__status,
.pbl-session-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-base);
}

.tool-card__heading h2 { font-size: 19px; }
.tool-card__description { margin: 0; color: var(--text-secondary); line-height: 1.75; }
.tool-action-row { justify-content: flex-start; flex-wrap: wrap; }

.tool-result,
.tool-status,
.pbl-template-contract,
.storm-result {
  margin: 0;
  padding: var(--space-base);
  border: 1px solid var(--border-light);
  border-radius: var(--radius-base);
  background: var(--bg-subtle);
  color: var(--text-secondary);
  font-size: 13px;
  line-height: 1.65;
}

.tool-result { display: flex; align-items: center; justify-content: space-between; gap: var(--space-base); }
.tool-result strong { display: block; color: var(--text-primary); }
.tool-result span { display: block; margin-top: 2px; }
.tool-result--error,
.tool-status--error { border-color: #fecaca; background: #fef2f2; color: #991b1b; }

.tool-field { display: grid; gap: 7px; color: var(--text-primary); font-size: 13px; font-weight: 600; }
.tool-field input,
.tool-field select,
.tool-field textarea {
  width: 100%;
  box-sizing: border-box;
  border: 1px solid var(--border-normal);
  border-radius: var(--radius-base);
  outline: none;
  padding: 10px 12px;
  color: var(--text-primary);
  background: #fff;
  font: inherit;
  font-weight: 400;
}
.tool-field textarea { resize: vertical; min-height: 116px; font-family: 'SFMono-Regular', Consolas, monospace; line-height: 1.55; }
.tool-field input:focus,
.tool-field select:focus,
.tool-field textarea:focus { border-color: var(--primary-color); box-shadow: 0 0 0 3px rgba(30, 120, 255, 0.11); }

.pbl-template-contract { background: linear-gradient(135deg, #fbfdff, #f2f8ff); }
.pbl-template-contract__meta { display: flex; flex-wrap: wrap; gap: 6px 18px; margin-bottom: 10px; color: #3973a8; }
.pbl-template-contract summary { cursor: pointer; color: var(--text-primary); font-weight: 700; }
.pbl-milestones { display: grid; gap: 8px; margin: 12px 0 0; padding-left: 20px; }
.pbl-milestones ul { display: grid; gap: 5px; margin: 5px 0 0; padding-left: 18px; }
.pbl-milestones li span { display: block; color: var(--text-primary); }
.pbl-milestones code { color: #3973a8; font-size: 12px; }
.pbl-session-header { padding-top: 2px; color: #3973a8; font-size: 13px; }
.pbl-submissions { display: grid; gap: 7px; margin: 0; padding: 0; list-style: none; }
.pbl-submissions li { display: grid; grid-template-columns: 1fr auto; gap: 1px 14px; padding: 9px 0; border-bottom: 1px dashed var(--border-light); color: var(--text-secondary); }
.pbl-submissions strong { color: var(--text-primary); }
.pbl-submissions small { grid-column: 1 / -1; }

.storm-result { display: grid; gap: var(--space-base); background: linear-gradient(135deg, #fcfdff, #f5faff); }
.storm-result__status { justify-content: flex-start; flex-wrap: wrap; color: #3973a8; }
.storm-result__insufficient { margin: 0; padding: 10px 12px; border-left: 3px solid var(--warning-color); background: #fffbeb; color: #92400e; }
.storm-section { padding-top: var(--space-base); border-top: 1px solid var(--border-light); }
.storm-section h3 { margin: 0 0 7px; color: var(--text-primary); font-size: 15px; }
.storm-section ul { display: grid; gap: 5px; margin: 0; padding-left: 20px; }
.storm-citations { margin-top: 8px !important; color: #3973a8; font-family: 'SFMono-Regular', Consolas, monospace; font-size: 12px; }
.tools-footnote { margin: 0; color: var(--text-tertiary); font-size: 12px; line-height: 1.65; }

@media (max-width: 900px) {
  .tools-grid { grid-template-columns: 1fr; }
  .tool-card--storm { grid-column: auto; }
}

@media (max-width: 640px) {
  .tools-context { grid-template-columns: 54px minmax(0, 1fr); gap: 14px; }
  .tools-context__accent { width: 54px; height: 54px; border-radius: 15px 15px 15px 3px; font-size: 23px; }
  .tools-context h2 { font-size: 19px; }
  .tool-card__heading { align-items: flex-start; }
  .tool-result { align-items: flex-start; flex-direction: column; }
}
</style>
