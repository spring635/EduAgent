<template>
  <section
    class="generation-initial"
    aria-labelledby="generation-initial-title"
  >
    <div class="generation-initial__inner">
      <header class="generation-initial__intro">
        <h1 id="generation-initial-title">
          生成个性化课程
        </h1>
        <p>告诉 EduAgent 你想达到的学习目标。</p>
      </header>

      <div class="generation-initial__form-grid">
        <form
          class="generation-goal-card"
          :class="{ 'generation-goal-card--expanded': clarificationQuestions.length > 0 }"
          @submit.prevent="handleSubmit"
        >
          <label for="generation-learning-goal">
            <el-icon aria-hidden="true"><MagicStick /></el-icon>
            <span>你的学习目标是什么？</span>
          </label>

          <textarea
            id="generation-learning-goal"
            :value="modelValue"
            maxlength="500"
            data-testid="generation-goal-input"
            placeholder="例如：我有 Python 后端基础，希望掌握从文档处理到检索评估的完整 RAG 开发流程。"
            @input="emit('update:modelValue', ($event.target as HTMLTextAreaElement).value)"
          />

          <div class="generation-goal-card__footer">
            <div
              class="generation-goal-card__presets"
              aria-label="推荐学习目标"
            >
              <span>试试这些目标：</span>
              <button
                v-for="preset in presets"
                :key="preset"
                type="button"
                data-testid="generation-preset"
                @click="emit('update:modelValue', preset)"
              >
                {{ preset }}
              </button>
            </div>

            <button
              type="submit"
              class="generation-goal-card__submit"
              :disabled="submitting"
            >
              {{ submitting ? '正在创建任务…' : '开始生成课程' }}
            </button>
          </div>

          <p
            v-if="userAction && userAction.code !== 'provide_clarification'"
            class="generation-goal-card__notice"
          >
            {{ userAction.message }}
          </p>

          <div
            v-if="clarificationQuestions.length"
            class="generation-clarification"
          >
            <strong>请补充以下信息</strong>
            <label
              v-for="question in clarificationQuestions"
              :key="question"
            >
              <span>{{ question }}</span>
              <input
                v-model="clarificationAnswers[question]"
                type="text"
              >
            </label>
            <button
              type="button"
              :disabled="!clarificationComplete || submitting"
              @click="emit('clarify', { ...clarificationAnswers })"
            >
              继续生成
            </button>
          </div>
        </form>

        <aside
          class="generation-profile-card"
          aria-labelledby="generation-profile-title"
        >
          <h2 id="generation-profile-title">
            <el-icon aria-hidden="true">
              <User />
            </el-icon>
            当前学习画像
          </h2>

          <div
            v-if="profileStore.profileLoading && !visualProfile"
            class="generation-profile-card__loading"
          >
            <span
              v-for="index in 3"
              :key="index"
            />
          </div>

          <ul v-else-if="profileRows.length" class="generation-profile-card__rows">
            <li
              v-for="row in profileRows"
              :key="row.key"
              class="generation-profile-card__row"
            >
              <el-icon aria-hidden="true" class="generation-profile-card__row-icon">
                <component :is="row.icon" />
              </el-icon>
              <div class="generation-profile-card__row-body">
                <span class="generation-profile-card__row-label">{{ row.label }}</span>
                <div
                  v-if="row.kind === 'tags'"
                  class="generation-profile-card__tags"
                >
                  <span
                    v-for="tag in row.tags"
                    :key="tag"
                    class="generation-profile-card__tag"
                  >
                    {{ tag }}
                  </span>
                </div>
                <span
                  v-else
                  class="generation-profile-card__text"
                >{{ row.value }}</span>
              </div>
            </li>
          </ul>

          <div
            v-else
            class="generation-profile-card__empty"
          >
            <el-icon aria-hidden="true">
              <User />
            </el-icon>
            <strong>暂未获取到学习画像</strong>
            <span>完成学习画像后，课程规划会更贴合你的基础与偏好。</span>
            <button
              type="button"
              class="generation-profile-card__improve"
              data-testid="improve-profile"
              @click="goImproveProfile"
            >
              完善学习画像
            </button>
          </div>
        </aside>
      </div>

      <section
        class="generation-method"
        aria-labelledby="generation-method-title"
      >
        <header>
          <h2 id="generation-method-title">
            课程将如何生成
          </h2>
          <p>我们将基于你的目标与画像，生成真正适合你的课程内容。</p>
        </header>

        <ol>
          <li
            v-for="(stage, index) in stages"
            :key="stage.title"
          >
            <span class="generation-method__number">{{ String(index + 1).padStart(2, '0') }}</span>
            <div>
              <strong>{{ stage.title }}</strong>
              <p>{{ stage.description }}</p>
            </div>
            <el-icon
              v-if="index < stages.length - 1"
              class="generation-method__arrow"
              aria-hidden="true"
            >
              <ArrowRight />
            </el-icon>
          </li>
        </ol>
      </section>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, type Component } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import {
  Aim,
  ArrowRight,
  MagicStick,
  Monitor,
  School,
  User,
} from '@element-plus/icons-vue'
import { useProfileStore } from '@/stores/profile'
import { useUserStore } from '@/stores/user'
import type { GenerationUserAction } from '@/composables/useGenerationTask'
import { promptLoginRequired } from '@/utils/login-required'
import { resolveVisualFixture } from '@/utils/visual-fixture'

interface ProfileRow {
  key: string
  icon: Component
  label: string
  /** 'tags' = 以 chip 列表渲染；'text' = 单行文本 */
  kind: 'tags' | 'text'
  tags?: string[]
  value?: string
}

const props = withDefaults(defineProps<{
  modelValue: string
  submitting: boolean
  userAction?: GenerationUserAction | null
  clarificationQuestions: string[]
}>(), {
  userAction: null,
})

const emit = defineEmits<{
  'update:modelValue': [value: string]
  submit: [value: string]
  clarify: [answers: Record<string, string>]
}>()

const route = useRoute()
const router = useRouter()
const profileStore = useProfileStore()
const userStore = useUserStore()
const visualFixture = resolveVisualFixture(route.query?.__visual)
const visualProfile = visualFixture === 'generation-initial'
const clarificationAnswers = reactive<Record<string, string>>({})

const presets = [
  '零基础理解 RAG 完整流程',
  '开发一个完整的 RAG API',
  '提升企业知识库检索效果',
]

const stages = [
  { title: '理解你的学习目标', description: '解析目标，明确学习范围与重点。' },
  { title: '分析画像并规划课程', description: '结合你的背景与偏好，规划学习路径。' },
  { title: '检索知识并生成内容', description: '检索优质知识与案例，生成课程内容。' },
  { title: '审核质量并整理课程', description: '多维评估并优化，形成完整课程。' },
]

const profileRows = computed<ProfileRow[]>(() => {
  if (visualProfile) {
    return [
      { key: 'visual-stack', icon: Monitor, label: '技术栈', kind: 'text', value: 'Python / 后端开发者' },
      { key: 'visual-level', icon: School, label: '当前水平', kind: 'text', value: '已有基础' },
      { key: 'visual-pref', icon: Aim, label: '偏好方式', kind: 'text', value: '偏好项目实战' },
    ]
  }

  if (!profileStore.hasProfileSummary) return []
  const summary = profileStore.generationProfileSummary
  const rows: ProfileRow[] = []

  // 优势能力：以 chip 列表渲染，便于学习者一眼看到自己的能力标签
  if (summary.strengths.length) {
    rows.push({
      key: 'strengths',
      icon: Monitor,
      label: '优势能力',
      kind: 'tags',
      tags: summary.strengths,
    })
  }
  if (summary.level?.trim()) {
    rows.push({
      key: 'level',
      icon: School,
      label: '当前水平',
      kind: 'text',
      value: summary.level,
    })
  }
  // 偏好方式同样以 chip 列表展示，避免将 code_first 等英文标签
  // 拼接成一段长字符串造成阅读困难
  if (summary.preference?.trim()) {
    const tags = summary.preference.split(/[、,，]/).map((tag) => tag.trim()).filter(Boolean)
    if (tags.length > 1) {
      rows.push({
        key: 'preference',
        icon: Aim,
        label: '偏好方式',
        kind: 'tags',
        tags,
      })
    } else {
      rows.push({
        key: 'preference',
        icon: Aim,
        label: '偏好方式',
        kind: 'text',
        value: summary.preference,
      })
    }
  }
  // 推荐方向：以 chip 列表渲染
  if (summary.recommendation?.trim()) {
    const tags = summary.recommendation.split(/[→>]/).map((tag) => tag.trim()).filter(Boolean)
    if (tags.length > 1) {
      rows.push({
        key: 'recommendation',
        icon: MagicStick,
        label: '推荐方向',
        kind: 'tags',
        tags,
      })
    } else {
      rows.push({
        key: 'recommendation',
        icon: MagicStick,
        label: '推荐方向',
        kind: 'text',
        value: summary.recommendation,
      })
    }
  }
  return rows
})

const clarificationComplete = computed(() => props.clarificationQuestions.every(
  (question) => clarificationAnswers[question]?.trim(),
))

onMounted(() => {
  if (!visualProfile && userStore.isLoggedIn && !profileStore.profileData) {
    void profileStore.loadProfile()
  }
})

function handleSubmit() {
  const value = props.modelValue.trim()
  if (props.submitting) return
  if (!value) {
    ElMessage.warning('请输入想要学习的内容')
    return
  }
  emit('submit', value)
}

function goImproveProfile() {
  if (visualProfile) return
  if (!userStore.ensureValidSession()) {
    void promptLoginRequired(router, route, { message: '完善学习画像需要登录后才能使用。' })
    return
  }
  void router.push('/questionnaire')
}
</script>

<style scoped lang="scss">
.generation-initial {
  min-height: calc(100vh - var(--ea-header-height) - var(--ea-footer-min-height));
  color: var(--ea-text-primary);
  background: #fff;
}

.generation-initial__inner {
  width: min(var(--ea-generation-initial-max-width), calc(100% - 40px));
  margin: 0 auto;
  padding-top: 43px;
}

.generation-initial__intro {
  text-align: center;
}

.generation-initial__intro h1 {
  margin: 0;
  font-size: 48px;
  font-weight: 700;
  line-height: 60px;
  letter-spacing: 0;
}

.generation-initial__intro p {
  margin-top: 10px;
  color: var(--ea-text-secondary);
  font-size: 20px;
  line-height: 28px;
}

.generation-initial__form-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 278px;
  align-items: stretch;
  gap: 32px;
  margin-top: 28px;
}

.generation-goal-card,
.generation-profile-card,
.generation-method {
  border: 1px solid var(--ea-border);
  border-radius: var(--ea-radius-md);
  background: #fff;
}

.generation-goal-card {
  height: 284px;
  padding: 27px 24px 22px;
}

.generation-goal-card--expanded {
  height: auto;
}

.generation-goal-card > label {
  display: flex;
  align-items: center;
  gap: 10px;
  height: 24px;
  color: #111827;
  font-size: 16px;
  font-weight: 600;
}

.generation-goal-card > label .el-icon {
  color: var(--ea-primary);
  font-size: 20px;
}

.generation-goal-card > textarea {
  display: block;
  width: 100%;
  height: 112px;
  margin-top: 20px;
  padding: 13px 16px;
  resize: none;
  color: var(--ea-text-primary);
  font: inherit;
  font-size: 14px;
  line-height: 1.65;
  border: 1px solid var(--ea-border-strong);
  border-radius: var(--ea-radius-control);
  outline: none;
  transition: border-color 0.18s ease, box-shadow 0.18s ease;
}

.generation-goal-card > textarea::placeholder {
  color: var(--ea-text-secondary);
  opacity: 1;
}

.generation-goal-card > textarea:focus {
  border-color: var(--ea-primary);
  box-shadow: 0 0 0 3px rgba(7, 84, 254, 0.12);
}

.generation-goal-card__footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  margin-top: 24px;
}

.generation-goal-card__presets {
  display: flex;
  min-width: 0;
  align-items: center;
  gap: 8px;
  color: var(--ea-text-secondary);
  font-size: 12px;
  white-space: nowrap;
}

.generation-goal-card__presets button {
  height: 30px;
  padding: 0 13px;
  overflow: hidden;
  color: var(--ea-text-secondary);
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
  border-radius: 15px;
  background: #f4f6f8;
}

.generation-goal-card__presets button:hover {
  color: var(--ea-primary);
  background: var(--ea-primary-soft);
}

.generation-goal-card__submit {
  min-width: 140px;
  height: 44px;
  padding: 0 20px;
  color: #fff;
  font-size: 14px;
  font-weight: 600;
  border-radius: var(--ea-radius-control);
  background: var(--ea-primary);
  box-shadow: 0 4px 10px rgba(7, 84, 254, 0.12);
}

.generation-goal-card__submit:hover:not(:disabled) {
  background: var(--ea-primary-hover);
}

.generation-goal-card__submit:disabled {
  cursor: not-allowed;
  opacity: 0.52;
}

.generation-goal-card__notice {
  margin-top: 10px;
  color: var(--ea-danger);
  font-size: 12px;
}

.generation-clarification {
  display: grid;
  gap: 10px;
  margin-top: 18px;
  padding-top: 16px;
  border-top: 1px solid var(--ea-border-light);
}

.generation-clarification label {
  display: grid;
  gap: 5px;
  color: var(--ea-text-secondary);
  font-size: 12px;
}

.generation-clarification input {
  height: 38px;
  padding: 0 10px;
  border: 1px solid var(--ea-border);
  border-radius: var(--ea-radius-control);
}

.generation-clarification > button {
  justify-self: end;
  height: 38px;
  padding: 0 18px;
  color: #fff;
  border-radius: var(--ea-radius-control);
  background: var(--ea-primary);
}

.generation-profile-card {
  height: 284px;
  padding: 28px 26px;
  overflow: hidden;
}

.generation-profile-card h2 {
  display: flex;
  align-items: center;
  gap: 10px;
  margin: 0;
  color: #111827;
  font-size: 16px;
  font-weight: 600;
}

.generation-profile-card h2 .el-icon {
  color: var(--ea-text-secondary);
  font-size: 22px;
}

.generation-profile-card ul {
  display: grid;
  max-height: 188px;
  gap: 18px;
  margin-top: 30px;
  padding-right: 5px;
  overflow-y: auto;
  scrollbar-width: thin;
  scrollbar-color: #d8dee8 transparent;
}

.generation-profile-card__rows {
  list-style: none;
  margin: 0;
  padding: 0;
}

.generation-profile-card__row {
  display: flex;
  align-items: flex-start;
  min-width: 0;
  gap: 12px;
  color: var(--ea-text-secondary);
  font-size: 13px;
}

.generation-profile-card__row-icon {
  flex: 0 0 auto;
  width: 22px;
  margin-top: 2px;
  color: var(--ea-text-secondary);
  font-size: 19px;
}

.generation-profile-card__row-body {
  display: flex;
  flex: 1;
  min-width: 0;
  flex-direction: column;
  gap: 6px;
}

.generation-profile-card__row-label {
  font-size: 12px;
  font-weight: 600;
  color: #6b7280;
  letter-spacing: 0.2px;
}

.generation-profile-card__text {
  font-size: 13px;
  line-height: 1.55;
  color: var(--ea-text-primary);
  overflow-wrap: anywhere;
}

.generation-profile-card__tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.generation-profile-card__tag {
  display: inline-flex;
  align-items: center;
  max-width: 100%;
  padding: 3px 9px;
  font-size: 12px;
  font-weight: 500;
  color: var(--ea-primary);
  background: var(--ea-primary-soft);
  border: 1px solid rgba(7, 84, 254, 0.18);
  border-radius: 999px;
  overflow-wrap: anywhere;
}

.generation-profile-card li {
  display: flex;
  align-items: flex-start;
  min-width: 0;
  gap: 13px;
  color: var(--ea-text-secondary);
  font-size: 14px;
}

.generation-profile-card li > span {
  min-width: 0;
  overflow-wrap: anywhere;
  line-height: 1.55;
}

.generation-profile-card li .el-icon {
  flex: 0 0 auto;
  width: 23px;
  color: var(--ea-text-secondary);
  font-size: 21px;
}

.generation-profile-card__loading {
  display: grid;
  gap: 22px;
  margin-top: 32px;
}

.generation-profile-card__loading span {
  width: 82%;
  height: 16px;
  border-radius: 5px;
  background: var(--ea-skeleton);
}

.generation-profile-card__empty {
  display: flex;
  align-items: center;
  margin-top: 30px;
  color: var(--ea-text-tertiary);
  flex-direction: column;
  gap: 6px;
  text-align: center;
}

.generation-profile-card__empty > .el-icon {
  font-size: 32px;
}

.generation-profile-card__empty strong {
  color: var(--ea-text-secondary);
  font-size: 13px;
}

.generation-profile-card__empty span {
  font-size: 11px;
  line-height: 1.5;
}

.generation-profile-card__empty button {
  margin-top: 2px;
  padding: 0;
  color: var(--ea-primary);
  font-size: 12px;
  font: inherit;
  background: none;
  border: 0;
  cursor: pointer;
}

.generation-profile-card__empty button:hover {
  text-decoration: underline;
}

.generation-method {
  height: 253px;
  margin-top: 31px;
  padding: 20px 28px 22px;
}

.generation-method > header {
  text-align: center;
}

.generation-method h2 {
  margin: 0;
  color: #111827;
  font-size: 20px;
  font-weight: 600;
  line-height: 30px;
}

.generation-method > header p {
  margin-top: 3px;
  color: var(--ea-text-secondary);
  font-size: 12px;
  line-height: 20px;
}

.generation-method ol {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  margin-top: 26px;
}

.generation-method li {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: flex-start;
  min-width: 0;
  flex-direction: column;
  text-align: center;
}

.generation-method__number {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 48px;
  height: 48px;
  color: var(--ea-primary);
  font-size: 18px;
  font-weight: 600;
  border-radius: 50%;
  background: var(--ea-primary-soft);
}

.generation-method li strong {
  display: block;
  margin-top: 13px;
  color: #111827;
  font-size: 14px;
  font-weight: 600;
}

.generation-method li p {
  margin-top: 5px;
  color: var(--ea-text-secondary);
  font-size: 11px;
  line-height: 1.5;
}

.generation-method__arrow {
  position: absolute;
  top: 22px;
  right: -10px;
  color: var(--ea-text-disabled);
  font-size: 28px;
}

@media (max-width: 1180px) {
  .generation-initial__inner {
    padding-bottom: 32px;
  }

  .generation-initial__form-grid {
    grid-template-columns: minmax(0, 1fr) 260px;
    gap: 20px;
  }

  .generation-goal-card {
    height: auto;
  }

  .generation-goal-card__footer {
    align-items: flex-start;
    flex-direction: column;
  }

  .generation-goal-card__presets {
    flex-wrap: wrap;
    white-space: normal;
  }
}

@media (max-width: 820px) {
  .generation-initial__inner {
    width: calc(100% - 32px);
    padding-top: 30px;
  }

  .generation-initial__intro h1 {
    font-size: 30px;
    line-height: 1.3;
  }

  .generation-initial__form-grid {
    grid-template-columns: 1fr;
    margin-top: 28px;
  }

  .generation-profile-card {
    height: auto;
    min-height: 220px;
  }

  .generation-method {
    height: auto;
  }

  .generation-method ol {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 28px 12px;
  }

  .generation-method__arrow {
    display: none;
  }
}

@media (max-width: 520px) {
  .generation-goal-card,
  .generation-profile-card,
  .generation-method {
    padding-right: 18px;
    padding-left: 18px;
  }

  .generation-method ol {
    grid-template-columns: 1fr;
  }
}
</style>
