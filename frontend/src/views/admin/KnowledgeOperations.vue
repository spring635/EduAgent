<template>
  <section>
    <AdminPageHeader
      title="知识运营"
      eyebrow="STAGE 12B CONTROLLED OPERATIONS"
      description="受控写操作均写入管理审计；入库/建索引/发布仅限 test/demo 数据作用域，正式 scope 需正式 Provider 验收后另行开放。"
    />

    <el-tabs v-model="activeTab">
      <el-tab-pane label="文档入库" name="ingest">
        <section class="panel">
          <el-form label-width="140px" label-position="left">
            <el-form-item label="知识库 ID" required>
              <el-input v-model="ingestForm.knowledgeBaseId" placeholder="如 kb-rag" />
            </el-form-item>
            <el-form-item label="版本">
              <el-input v-model="ingestForm.version" placeholder="manual-upload" />
            </el-form-item>
            <el-form-item label="数据作用域">
              <el-radio-group v-model="ingestForm.dataScope">
                <el-radio value="test">test</el-radio>
                <el-radio value="demo">demo</el-radio>
              </el-radio-group>
            </el-form-item>
            <el-form-item label="Markdown 文件" required>
              <input type="file" accept=".md,.markdown,.txt" @change="onFileChange" />
            </el-form-item>
            <el-form-item>
              <el-button type="primary" :loading="ingesting" :disabled="!ingestForm.file" @click="submitIngest">
                执行入库（本地规则解析，无外部 Provider）
              </el-button>
            </el-form-item>
          </el-form>
          <el-alert v-if="ingestResult" :closable="false" type="success" show-icon
            :title="`文档 #${ingestResult.document_id} 已入库：${ingestResult.chunk_count} 个 chunk（execution_mode=${ingestResult.execution_mode}, provider_role=${ingestResult.provider_role}）`" />
        </section>
      </el-tab-pane>

      <el-tab-pane label="索引生命周期" name="index">
        <section class="panel">
          <el-form label-width="140px" label-position="left">
            <el-form-item label="知识库 ID" required>
              <el-input v-model="indexForm.knowledgeBaseId" placeholder="如 kb-rag" />
            </el-form-item>
            <el-form-item label="数据作用域">
              <el-radio-group v-model="indexForm.dataScope">
                <el-radio value="test">test</el-radio>
                <el-radio value="demo">demo</el-radio>
              </el-radio-group>
            </el-form-item>
            <el-form-item label="索引 key">
              <el-input v-model="indexForm.indexKey" placeholder="default" />
            </el-form-item>
            <el-form-item label="当前指针 revision" required>
              <el-input-number v-model="indexForm.expectedRevision" :min="0" :precision="0" />
              <span class="form-hint">CAS 必填；成功激活/回滚后会自动更新。</span>
            </el-form-item>
            <el-form-item label="索引版本 ID">
              <el-input-number v-model="indexForm.indexVersionId" :min="1" />
            </el-form-item>
            <el-form-item>
              <el-button type="primary" :loading="building" @click="submitBuild">构建索引</el-button>
              <el-button v-if="indexForm.indexVersionId" :loading="validating" @click="submitValidate">校验</el-button>
              <el-button v-if="indexForm.indexVersionId" :loading="activating" @click="submitActivate">激活</el-button>
              <el-button v-if="indexForm.indexVersionId" :loading="rollingBack" @click="submitRollback">回滚</el-button>
            </el-form-item>
          </el-form>
          <el-alert v-if="indexResult" :closable="false" type="success" show-icon :title="indexResult" />
        </section>
      </el-tab-pane>

      <el-tab-pane label="内容发布/撤销" name="release">
        <section class="panel">
          <el-form label-width="140px" label-position="left">
            <el-form-item label="知识库 ID" required>
              <el-input v-model="releaseForm.knowledgeBaseId" placeholder="如 kb-rag" />
            </el-form-item>
            <el-form-item label="数据作用域">
              <el-radio-group v-model="releaseForm.dataScope">
                <el-radio value="test">test</el-radio>
                <el-radio value="demo">demo</el-radio>
              </el-radio-group>
            </el-form-item>
            <el-form-item label="知识库版本" required>
              <el-input v-model="releaseForm.knowledgeBaseVersion" placeholder="必须与活动文档修订和 canonical chunks 完全一致" />
            </el-form-item>
            <el-form-item label="索引版本 ID" required>
              <el-input-number v-model="releaseForm.indexVersionId" :min="1" />
            </el-form-item>
            <el-form-item label="发布指针 revision" required>
              <el-input-number v-model="releaseForm.expectedRevision" :min="0" :precision="0" />
              <span class="form-hint">提交前会读取当前指针，写入仍由服务端 CAS 校验。</span>
            </el-form-item>
            <el-form-item label="备注">
              <el-input v-model="releaseForm.note" />
            </el-form-item>
            <el-form-item>
              <el-button type="primary" :loading="publishing" @click="submitPublish">发布（append-only，不覆盖历史）</el-button>
            </el-form-item>
          </el-form>
          <el-alert v-if="releaseResult" :closable="false" type="success" show-icon :title="`发布 ${releaseResult.release_key}（status=${releaseResult.status}）`" />

          <h3 class="sub">发布历史</h3>
          <AdminStatePanel v-if="releasesState !== 'ready'" :state="releasesState" :message="releasesMessage" @retry="loadReleases" />
          <el-table v-else :data="releases()" size="small" style="width: 100%">
            <el-table-column prop="id" label="ID" width="60" />
            <el-table-column prop="release_key" label="发布 key" min-width="200" />
            <el-table-column prop="knowledge_base_version" label="版本" min-width="120" />
            <el-table-column prop="release_revision" label="发布修订" width="100" />
            <el-table-column prop="data_scope" label="scope" width="80" />
            <el-table-column label="当前指针" width="110">
              <template #default="{ row }">
                <AdminStatusTag :value="row.is_active ? 'active' : 'history'" />
              </template>
            </el-table-column>
            <el-table-column prop="status" label="状态" width="100">
              <template #default="{ row }">
                <AdminStatusTag :value="row.status" />
              </template>
            </el-table-column>
            <el-table-column prop="published_at" label="发布时间" min-width="160" />
            <el-table-column label="操作" width="120" fixed="right">
              <template #default="{ row }">
                <el-button v-if="row.is_active" size="small" type="danger" @click="submitRevoke(row)">
                  撤销
                </el-button>
              </template>
            </el-table-column>
          </el-table>
        </section>
      </el-tab-pane>

      <el-tab-pane label="课程知识绑定" name="course-binding">
        <section class="panel" data-testid="course-binding-panel">
          <p class="binding-intro">
            仅管理员可为 test/demo 课程写入 Course→KnowledgeBase/index 绑定。请先显式读取服务端状态，再填齐目标并提交；客户端不推断版本、状态或证据来源。
          </p>
          <el-form label-width="140px" label-position="left">
            <el-form-item label="课程 ID" required>
              <el-input-number
                v-model="courseBindingForm.courseId"
                :min="1"
                :precision="0"
                data-testid="course-binding-course-id"
                @update:model-value="clearCourseBindingStatus"
              />
            </el-form-item>
            <el-form-item label="数据作用域">
              <el-radio-group v-model="courseBindingForm.dataScope" @change="clearCourseBindingStatus">
                <el-radio value="test">test</el-radio>
                <el-radio value="demo">demo</el-radio>
              </el-radio-group>
            </el-form-item>
            <el-form-item label="知识库 ID" required>
              <el-input
                v-model="courseBindingForm.knowledgeBaseId"
                placeholder="如 kb-rag"
                data-testid="course-binding-kb-id"
              />
            </el-form-item>
            <el-form-item label="知识库版本" required>
              <el-input
                v-model="courseBindingForm.knowledgeBaseVersion"
                placeholder="必须与活动 Content Release 完全一致"
                data-testid="course-binding-kb-version"
              />
            </el-form-item>
            <el-form-item label="索引版本 ID" required>
              <el-input-number
                v-model="courseBindingForm.indexVersionId"
                :min="1"
                :precision="0"
                data-testid="course-binding-index-version"
              />
            </el-form-item>
            <el-form-item label="当前 binding revision">
              <span v-if="courseBindingStatus" data-testid="course-binding-revision">
                {{ courseBindingStatus.binding_revision }}
              </span>
              <span v-else class="form-hint">请先读取服务端当前绑定；无绑定时 revision 为 0。</span>
            </el-form-item>
            <el-form-item>
              <el-button
                :loading="courseBindingReading"
                :disabled="courseBindingSubmitting"
                data-testid="course-binding-read"
                @click="loadCourseBindingStatus"
              >
                读取当前绑定
              </el-button>
              <el-button
                type="primary"
                :loading="courseBindingSubmitting"
                :disabled="!canSubmitCourseBinding || courseBindingReading"
                data-testid="course-binding-submit"
                @click="submitCourseBinding"
              >
                写入绑定（CAS，提交前复核）
              </el-button>
            </el-form-item>
          </el-form>

          <div
            v-if="courseBindingStatusState === 'ready' && courseBindingStatus"
            class="binding-current"
            data-testid="course-binding-current"
          >
            <p>服务端当前 binding revision：<strong>{{ courseBindingStatus.binding_revision }}</strong></p>
            <dl v-if="courseBindingStatus.active_binding" class="binding-current-grid">
              <div>
                <dt>课程 / scope</dt>
                <dd>{{ courseBindingStatus.active_binding.course_id }} / {{ courseBindingStatus.active_binding.data_scope }}</dd>
              </div>
              <div>
                <dt>知识库</dt>
                <dd>{{ courseBindingStatus.active_binding.knowledge_base_id }}</dd>
              </div>
              <div>
                <dt>知识库版本</dt>
                <dd>{{ courseBindingStatus.active_binding.knowledge_base_version }}</dd>
              </div>
              <div>
                <dt>索引版本</dt>
                <dd>#{{ courseBindingStatus.active_binding.index_version_id }}</dd>
              </div>
              <div>
                <dt>绑定版本</dt>
                <dd>{{ courseBindingStatus.active_binding.binding_version }}</dd>
              </div>
            </dl>
            <p v-else class="form-hint">当前 scope 尚无活动绑定；服务端 revision 仍会作为首次创建的 CAS token。</p>
            <p
              v-if="!courseBindingStatus.authority_valid"
              class="binding-notice binding-notice--warning binding-authority-notice"
              data-testid="course-binding-authority-invalid"
            >
              服务端实时复核未通过（authority_valid=false）。active binding 仅是历史账本（或当前为空），不能作为当前检索授权；仍可使用此 revision 提交 CAS 替换。
            </p>
            <p
              v-else
              class="binding-authority-valid"
              data-testid="course-binding-authority-valid"
            >
              服务端实时复核：当前 release、index 与 lineage 均有效。
            </p>
          </div>
          <p
            v-else-if="courseBindingStatusState === 'loading'"
            class="binding-notice"
            data-testid="course-binding-loading"
          >
            正在读取服务端当前绑定与 CAS revision…
          </p>
          <p
            v-else-if="courseBindingStatusState === 'unavailable'"
            class="binding-notice binding-notice--warning"
            data-testid="course-binding-unavailable"
          >
            {{ courseBindingStatusMessage }}
          </p>
          <p v-else class="binding-notice" data-testid="course-binding-not-read">
            尚未读取课程绑定；不会由客户端猜测或创建绑定。
          </p>
          <el-alert
            v-if="courseBindingResult"
            :closable="false"
            type="success"
            show-icon
            data-testid="course-binding-result"
            :title="`已${courseBindingResult.action === 'replaced' ? '替换' : '创建'} binding revision ${courseBindingResult.binding_version}；服务端已返回 release/index authority 回执。`"
          />
        </section>
      </el-tab-pane>

      <el-tab-pane label="评测运营" name="eval">
        <section class="panel">
          <h3 class="sub">评测运行（回链冻结评测基线）</h3>
          <AdminStatePanel v-if="evalState !== 'ready'" :state="evalState" :message="evalMessage" @retry="loadEvalRuns" />
          <el-table v-else :data="evalRuns()" size="small" style="width: 100%">
            <el-table-column prop="run_id" label="run id" min-width="200" />
            <el-table-column prop="dimension" label="维度" width="110" />
            <el-table-column prop="split" label="split" width="110" />
            <el-table-column prop="execution_mode" label="execution" width="120" />
            <el-table-column prop="provider_role" label="provider" width="100" />
            <el-table-column prop="data_scope" label="scope" width="80" />
            <el-table-column prop="case_passed" label="通过" width="70" />
            <el-table-column prop="denominator" label="分母" width="70" />
            <el-table-column prop="status" label="状态" width="110">
              <template #default="{ row }">
                <AdminStatusTag :value="row.status" />
              </template>
            </el-table-column>
          </el-table>
        </section>
      </el-tab-pane>
    </el-tabs>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import {
  activateAdminKnowledgeIndex,
  bindAdminCourseKnowledge,
  buildAdminKnowledgeIndex,
  getAdminCourseKnowledgeBindingStatus,
  getAdminGovernanceEvalRuns,
  getAdminGovernanceReleases,
  getAdminKnowledgeReleasePointerStatus,
  ingestAdminKnowledge,
  publishAdminKnowledgeRelease,
  revokeAdminKnowledgeRelease,
  rollbackAdminKnowledgeIndex,
  validateAdminKnowledgeIndex,
} from '@/api/admin'
import type {
  AdminContentRelease,
  AdminCourseKnowledgeBindingResult,
  AdminCourseKnowledgeBindingScope,
  AdminCourseKnowledgeBindingStatus,
  AdminEvalRun,
  AdminIngestResult,
  AdminPage,
  AdminReleaseResult,
} from '@/api/admin/types'
import { useAdminQuery } from '@/composables/useAdminQuery'
import AdminPageHeader from '@/components/admin/AdminPageHeader.vue'
import AdminStatePanel from '@/components/admin/AdminStatePanel.vue'
import AdminStatusTag from '@/components/admin/AdminStatusTag.vue'

const activeTab = ref('ingest')

// ---- ingest ----
const ingestForm = ref({ knowledgeBaseId: '', version: 'manual-upload', dataScope: 'test' as 'test' | 'demo', file: null as File | null })
const ingesting = ref(false)
const ingestResult = ref<AdminIngestResult | null>(null)

function onFileChange(event: Event) {
  const input = event.target as HTMLInputElement
  ingestForm.value.file = input.files?.[0] ?? null
}

async function submitIngest() {
  const { knowledgeBaseId, file } = ingestForm.value
  if (!knowledgeBaseId || !file) {
    ElMessage.warning('请填写知识库 ID 并选择文件。')
    return
  }
  ingesting.value = true
  try {
    ingestResult.value = await ingestAdminKnowledge(knowledgeBaseId, file, {
      knowledge_base_version: ingestForm.value.version || undefined,
      data_scope: ingestForm.value.dataScope,
    })
    ElMessage.success('入库成功，已记录管理审计。')
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '入库失败。')
  } finally {
    ingesting.value = false
  }
}

// ---- index ----
const indexForm = ref({
  knowledgeBaseId: '',
  dataScope: 'test' as 'test' | 'demo',
  indexKey: 'default',
  indexVersionId: undefined as number | undefined,
  expectedRevision: 0,
})
const building = ref(false)
const validating = ref(false)
const activating = ref(false)
const rollingBack = ref(false)
const indexResult = ref('')

async function submitBuild() {
  if (!indexForm.value.knowledgeBaseId) {
    ElMessage.warning('请填写知识库 ID。')
    return
  }
  building.value = true
  try {
    const result = await buildAdminKnowledgeIndex(indexForm.value.knowledgeBaseId, {
      data_scope: indexForm.value.dataScope,
      index_key: indexForm.value.indexKey,
    })
    indexForm.value.indexVersionId = result.index_version_id
    indexResult.value = `索引 #${result.index_version_id} 已构建（status=${result.status}, reused=${result.reused}），已记录审计。`
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '索引构建失败。')
  } finally {
    building.value = false
  }
}

async function submitValidate() {
  if (!indexForm.value.indexVersionId) return
  validating.value = true
  try {
    const result = await validateAdminKnowledgeIndex(indexForm.value.indexVersionId)
    indexResult.value = `索引 #${result.index_version_id} 校验结果：${result.status}`
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '索引校验失败。')
  } finally {
    validating.value = false
  }
}

async function submitActivate() {
  if (!indexForm.value.indexVersionId) return
  activating.value = true
  try {
    const result = await activateAdminKnowledgeIndex(indexForm.value.indexVersionId, indexForm.value.knowledgeBaseId, {
      data_scope: indexForm.value.dataScope,
      index_key: indexForm.value.indexKey,
      expected_revision: indexForm.value.expectedRevision,
    })
    if (typeof result.pointer_revision === 'number') indexForm.value.expectedRevision = result.pointer_revision
    indexResult.value = `索引 #${result.index_version_id} 已激活（status=${result.status}）。`
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '索引激活失败。')
  } finally {
    activating.value = false
  }
}

async function submitRollback() {
  if (!indexForm.value.indexVersionId) return
  rollingBack.value = true
  try {
    const result = await rollbackAdminKnowledgeIndex(indexForm.value.indexVersionId, indexForm.value.knowledgeBaseId, {
      data_scope: indexForm.value.dataScope,
      index_key: indexForm.value.indexKey,
      expected_revision: indexForm.value.expectedRevision,
    })
    if (typeof result.pointer_revision === 'number') indexForm.value.expectedRevision = result.pointer_revision
    indexResult.value = `索引 #${result.index_version_id} 已回滚（status=${result.status}）。`
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '索引回滚失败。')
  } finally {
    rollingBack.value = false
  }
}

// ---- release ----
const releaseForm = ref({
  knowledgeBaseId: '',
  dataScope: 'test' as 'test' | 'demo',
  knowledgeBaseVersion: '',
  indexVersionId: undefined as number | undefined,
  expectedRevision: 0,
  note: '',
})
const publishing = ref(false)
const releaseResult = ref<AdminReleaseResult | null>(null)

async function submitPublish() {
  if (!releaseForm.value.knowledgeBaseId || !releaseForm.value.knowledgeBaseVersion || !releaseForm.value.indexVersionId) {
    ElMessage.warning('请填写知识库 ID、精确版本和活动索引版本 ID。')
    return
  }
  const indexVersionId = releaseForm.value.indexVersionId
  publishing.value = true
  try {
    const pointer = await getAdminKnowledgeReleasePointerStatus(
      releaseForm.value.knowledgeBaseId,
      releaseForm.value.dataScope,
    )
    releaseForm.value.expectedRevision = pointer.pointer_revision
    releaseResult.value = await publishAdminKnowledgeRelease(releaseForm.value.knowledgeBaseId, {
      data_scope: releaseForm.value.dataScope,
      index_version_id: indexVersionId,
      knowledge_base_version: releaseForm.value.knowledgeBaseVersion,
      expected_revision: releaseForm.value.expectedRevision,
      note: releaseForm.value.note || undefined,
    })
    releaseForm.value.expectedRevision = releaseResult.value.pointer_revision
    await loadReleases()
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '发布失败。')
  } finally {
    publishing.value = false
  }
}

async function submitRevoke(row: AdminContentRelease) {
  try {
    const result = await revokeAdminKnowledgeRelease(row.id, row.pointer_revision, 'admin_revoke')
    releaseForm.value.expectedRevision = result.pointer_revision
    ElMessage.success(`发布 ${row.release_key} 已撤销（历史保留，可读可回放）。`)
    await loadReleases()
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '撤销失败。')
  }
}

// ---- Course -> KB/index binding ----
const courseBindingForm = ref({
  courseId: undefined as number | undefined,
  dataScope: 'test' as AdminCourseKnowledgeBindingScope,
  knowledgeBaseId: '',
  knowledgeBaseVersion: '',
  indexVersionId: undefined as number | undefined,
})
const courseBindingStatus = ref<AdminCourseKnowledgeBindingStatus | null>(null)
const courseBindingStatusState = ref<'idle' | 'loading' | 'ready' | 'unavailable'>('idle')
const courseBindingStatusMessage = ref('')
const courseBindingResult = ref<AdminCourseKnowledgeBindingResult | null>(null)
const courseBindingReading = ref(false)
const courseBindingSubmitting = ref(false)

const hasCompleteCourseBindingTarget = computed(() => (
  isPositiveInteger(courseBindingForm.value.courseId)
  && Boolean(courseBindingForm.value.knowledgeBaseId.trim())
  && Boolean(courseBindingForm.value.knowledgeBaseVersion.trim())
  && isPositiveInteger(courseBindingForm.value.indexVersionId)
))

const hasLoadedCourseBindingStatus = computed(() => {
  const status = courseBindingStatus.value
  return courseBindingStatusState.value === 'ready'
    && status !== null
    && status.course_id === courseBindingForm.value.courseId
    && status.data_scope === courseBindingForm.value.dataScope
})

const canSubmitCourseBinding = computed(() => (
  hasCompleteCourseBindingTarget.value && hasLoadedCourseBindingStatus.value
))

function isPositiveInteger(value: number | undefined): value is number {
  return typeof value === 'number' && Number.isInteger(value) && value > 0
}

function clearCourseBindingStatus() {
  courseBindingStatus.value = null
  courseBindingStatusState.value = 'idle'
  courseBindingStatusMessage.value = ''
  courseBindingResult.value = null
}

/** Read the server-owned CAS token. The client never infers a revision. */
async function loadCourseBindingStatus(): Promise<AdminCourseKnowledgeBindingStatus | null> {
  const { courseId, dataScope } = courseBindingForm.value
  if (!isPositiveInteger(courseId)) {
    courseBindingStatus.value = null
    courseBindingStatusState.value = 'unavailable'
    courseBindingStatusMessage.value = '无法读取当前课程知识绑定：请先填写有效的课程 ID。'
    return null
  }

  courseBindingReading.value = true
  courseBindingStatusState.value = 'loading'
  courseBindingStatusMessage.value = ''
  try {
    const status = await getAdminCourseKnowledgeBindingStatus(courseId, dataScope)
    if (
      status.course_id !== courseId
      || status.data_scope !== dataScope
      || !Number.isInteger(status.binding_revision)
      || status.binding_revision < 0
      || typeof status.authority_valid !== 'boolean'
    ) {
      throw new Error('invalid course binding status response')
    }
    courseBindingStatus.value = status
    courseBindingStatusState.value = 'ready'
    return status
  } catch {
    courseBindingStatus.value = null
    courseBindingStatusState.value = 'unavailable'
    courseBindingStatusMessage.value = '无法读取当前课程知识绑定；请核对管理员权限、课程 ID 和数据作用域后重试。'
    return null
  } finally {
    courseBindingReading.value = false
  }
}

async function submitCourseBinding() {
  if (!hasCompleteCourseBindingTarget.value) {
    ElMessage.warning('请填写课程 ID、知识库 ID、精确知识库版本和索引版本 ID。')
    return
  }
  if (!hasLoadedCourseBindingStatus.value) {
    ElMessage.warning('请先读取当前课程绑定及其 CAS revision。')
    return
  }

  const {
    courseId,
    dataScope,
    knowledgeBaseId,
    knowledgeBaseVersion,
    indexVersionId,
  } = courseBindingForm.value
  if (!isPositiveInteger(courseId) || !isPositiveInteger(indexVersionId)) return

  courseBindingSubmitting.value = true
  courseBindingResult.value = null
  try {
    const current = await loadCourseBindingStatus()
    if (!current) return
    if (current.course_id !== courseId || current.data_scope !== dataScope) {
      throw new Error('course binding form changed while refreshing CAS revision')
    }

    const result = await bindAdminCourseKnowledge({
      course_id: courseId,
      knowledge_base_id: knowledgeBaseId.trim(),
      knowledge_base_version: knowledgeBaseVersion.trim(),
      index_version_id: indexVersionId,
      data_scope: dataScope,
      expected_revision: current.binding_revision,
    })
    if (
      result.course_id !== courseId
      || result.data_scope !== dataScope
      || result.status !== 'active'
      || !Number.isInteger(result.binding_version)
      || result.binding_version <= current.binding_revision
    ) {
      throw new Error('invalid course binding write response')
    }

    courseBindingResult.value = result
    ElMessage.success(`课程知识绑定已${result.action === 'replaced' ? '替换' : '创建'}，并已记录管理审计。`)
    // The write receipt validates the mutation, but only the status endpoint
    // exposes the live release/index/lineage authority state. Never infer it.
    await loadCourseBindingStatus()
  } catch {
    courseBindingStatus.value = null
    courseBindingStatusState.value = 'unavailable'
    courseBindingStatusMessage.value = '课程知识绑定未完成；没有在客户端补写或猜测新 revision，请重新读取后再试。'
    ElMessage.error('课程知识绑定失败，请重新读取当前绑定后重试。')
  } finally {
    courseBindingSubmitting.value = false
  }
}

// ---- releases list ----
const { value: releasesData, state: releasesState, message: releasesMessage, reload: loadReleases } = useAdminQuery<AdminPage<AdminContentRelease>>(
  (signal) => getAdminGovernanceReleases({ page: 1, page_size: 20 }, { signal }),
)
const releases = () => releasesData.value?.items ?? []

// ---- eval runs ----
const { value: evalRunsData, state: evalState, message: evalMessage, reload: loadEvalRuns } = useAdminQuery<AdminPage<AdminEvalRun>>(
  (signal) => getAdminGovernanceEvalRuns({ page: 1, page_size: 20 }, { signal }),
)
const evalRuns = () => evalRunsData.value?.items ?? []

onMounted(() => {
  void loadReleases()
  void loadEvalRuns()
})
</script>

<style scoped lang="scss">
.panel {
  background: var(--el-bg-color);
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 12px;
  padding: 16px;
  margin-bottom: 16px;
}

.sub {
  margin: 20px 0 10px;
  font-size: 15px;
}

.form-hint {
  margin-left: 10px;
  color: var(--el-text-color-secondary);
  font-size: 12px;
}

.binding-intro,
.binding-notice {
  margin: 0 0 16px;
  color: var(--el-text-color-secondary);
  font-size: 13px;
  line-height: 1.7;
}

.binding-notice {
  margin-top: 4px;
  padding: 10px 12px;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 8px;
  background: var(--el-fill-color-lighter);
}

.binding-notice--warning {
  border-color: var(--el-color-warning-light-5);
  background: var(--el-color-warning-light-9);
  color: var(--el-color-warning-dark-2);
}

.binding-current {
  margin-top: 4px;
  padding: 12px;
  border: 1px solid var(--el-color-primary-light-7);
  border-radius: 8px;
  background: var(--el-color-primary-light-9);
}

.binding-current p {
  margin: 0;
  color: var(--el-text-color-regular);
}

.binding-authority-notice {
  margin: 12px 0 0;
}

.binding-authority-valid {
  margin-top: 12px !important;
  color: var(--el-color-success-dark-2) !important;
}

.binding-current-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
  gap: 12px;
  margin: 12px 0 0;
}

.binding-current-grid div {
  min-width: 0;
}

.binding-current-grid dt {
  color: var(--el-text-color-secondary);
  font-size: 12px;
}

.binding-current-grid dd {
  margin: 4px 0 0;
  overflow-wrap: anywhere;
  color: var(--el-text-color-primary);
  font-weight: 600;
}
</style>
