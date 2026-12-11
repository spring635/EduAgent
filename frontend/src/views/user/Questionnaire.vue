<template>
  <section
    class="questionnaire-page"
    aria-labelledby="questionnaire-title"
  >
    <div class="questionnaire-page__inner">
      <template v-if="questionnaireConfig">
        <header class="questionnaire-page__header">
          <span
            class="questionnaire-page__step"
            data-testid="questionnaire-step"
          >
            {{ currentStep + 1 }} / {{ stepCount }}
          </span>
          <h1 id="questionnaire-title">
            先了解一点你的学习情况
          </h1>
          <p>这些信息将帮助 EduAgent 为你规划更合适的 RAG 学习内容，之后也可以随时修改。</p>
        </header>

        <div class="questionnaire-page__questions">
          <section
            v-for="question in currentQuestions"
            :key="question.key"
            class="questionnaire-question"
            data-testid="questionnaire-question"
          >
            <h2>
              {{ question.title }}
              <span v-if="!question.required">选填</span>
            </h2>

            <div
              v-if="question.type === 'single'"
              class="questionnaire-question__options"
              role="radiogroup"
              :aria-label="question.title"
            >
              <label
                v-for="option in question.options"
                :key="option"
                class="questionnaire-option"
                :class="{ 'questionnaire-option--selected': isSelected(question, option) }"
                data-testid="questionnaire-option"
                :data-selected="String(isSelected(question, option))"
                @click.prevent="setSingleAnswer(question.key, option)"
              >
                <input
                  type="radio"
                  :name="question.key"
                  :value="option"
                  :checked="isSelected(question, option)"
                  @change="setSingleAnswer(question.key, option)"
                >
                <span>{{ option }}</span>
              </label>
            </div>

            <div
              v-else-if="question.type === 'multiple'"
              class="questionnaire-question__options"
              role="group"
              :aria-label="question.title"
            >
              <label
                v-for="option in question.options"
                :key="option"
                class="questionnaire-option"
                :class="{ 'questionnaire-option--selected': isSelected(question, option) }"
                data-testid="questionnaire-option"
                :data-selected="String(isSelected(question, option))"
                @click.prevent="toggleMultipleAnswer(question.key, option)"
              >
                <input
                  type="checkbox"
                  :name="question.key"
                  :value="option"
                  :checked="isSelected(question, option)"
                  @change="toggleMultipleAnswer(question.key, option)"
                >
                <span>{{ option }}</span>
              </label>
            </div>

            <input
              v-else
              :value="textAnswer(question.key)"
              class="questionnaire-question__text"
              data-testid="questionnaire-text-input"
              type="text"
              maxlength="300"
              :placeholder="question.placeholder || '请输入你的回答'"
              @input="setTextAnswer(question.key, $event)"
            >
          </section>
        </div>

        <p
          v-if="validationMessage"
          class="questionnaire-page__validation"
          role="alert"
        >
          {{ validationMessage }}
        </p>

        <footer class="questionnaire-page__actions">
          <button
            v-if="currentStep === 0"
            type="button"
            class="questionnaire-page__skip"
            data-testid="questionnaire-skip"
            @click="postponeQuestionnaire"
          >
            稍后完善
          </button>
          <button
            v-else
            type="button"
            class="questionnaire-page__back"
            data-testid="questionnaire-back"
            @click="previousStep"
          >
            上一步
          </button>

          <button
            v-if="currentStep < stepCount - 1"
            type="button"
            class="questionnaire-page__primary"
            data-testid="questionnaire-next"
            :disabled="!currentStepComplete"
            @click="nextStep"
          >
            下一步
          </button>
          <button
            v-else
            type="button"
            class="questionnaire-page__primary"
            data-testid="questionnaire-submit"
            :disabled="!allRequiredComplete || submitting"
            @click="submitQuestionnaire"
          >
            {{ submitting ? '正在生成画像…' : '完成并生成画像' }}
          </button>
        </footer>
      </template>

      <section
        v-else-if="loadingQuestionnaire"
        class="questionnaire-page__state"
        aria-live="polite"
      >
        <el-icon
          class="questionnaire-page__state-spinner"
          aria-hidden="true"
        >
          <Loading />
        </el-icon>
        <h1>正在准备学习问卷</h1>
        <p>请稍候，我们正在读取可填写的画像问题。</p>
      </section>

      <section
        v-else
        class="questionnaire-page__state"
        role="alert"
      >
        <h1>{{ loadError ? '问卷加载失败' : '问卷暂未配置' }}</h1>
        <p>{{ loadError || '后端暂未返回可填写的问卷配置，请稍后重试。' }}</p>
        <button
          type="button"
          @click="loadQuestionnaire"
        >
          重新加载
        </button>
      </section>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { Loading } from '@element-plus/icons-vue'
import { useRoute, useRouter } from 'vue-router'
import { ApiRequestError } from '@/api/request'
import { profileApi } from '@/api/profile'
import { useProfileStore } from '@/stores/profile'
import { useUserStore } from '@/stores/user'
import { promptLoginRequired } from '@/utils/login-required'
import { resolveVisualFixture } from '@/utils/visual-fixture'
import type { QuestionnaireConfig, QuestionnaireQuestion } from '@/types/profile'

type QuestionnaireFormData = Record<string, string | string[]>

const MAX_STEPS = 3
const route = useRoute()
const router = useRouter()
const profileStore = useProfileStore()
const userStore = useUserStore()
const visualFixture = computed(() => resolveVisualFixture(route.query?.__visual))
const questionnaireConfig = ref<QuestionnaireConfig | null>(null)
const formData = ref<QuestionnaireFormData>({})
const currentStep = ref(0)
const loadingQuestionnaire = ref(false)
const submitting = ref(false)
const loadError = ref('')
const validationMessage = ref('')

const fixtureConfig: QuestionnaireConfig = {
  version: 'visual-v1',
  questions: [
    {
      key: 'rag_level',
      title: '你目前对 RAG 的了解程度？',
      type: 'single',
      required: true,
      options: ['刚开始了解', '已经理解基本概念', '有实际开发或运营经验'],
    },
    {
      key: 'rag_goal',
      title: '你更希望通过学习达成什么目标？',
      type: 'single',
      required: true,
      options: ['理解完整流程', '完成可运行 Demo', '解决实际业务问题'],
    },
    {
      key: 'rag_preference',
      title: '你更偏好的学习方式是？',
      type: 'single',
      required: true,
      options: ['图文讲解', '实操练习', '项目驱动'],
    },
  ],
}

const questions = computed(() => questionnaireConfig.value?.questions ?? [])
const stepCount = computed(() => Math.min(MAX_STEPS, Math.max(1, questions.value.length)))
const currentQuestions = computed(() => {
  const total = questions.value.length
  if (!total) return []
  const start = Math.floor((currentStep.value * total) / stepCount.value)
  const end = Math.floor(((currentStep.value + 1) * total) / stepCount.value)
  return questions.value.slice(start, end)
})
const currentStepComplete = computed(() => currentQuestions.value.every(isQuestionComplete))
const allRequiredComplete = computed(() => questions.value.every(isQuestionComplete))

onMounted(() => {
  if (visualFixture.value === 'profile-questionnaire') {
    applyConfig(fixtureConfig, { rag_level: '刚开始了解' })
    return
  }
  void loadQuestionnaire()
})

async function loadQuestionnaire() {
  loadingQuestionnaire.value = true
  loadError.value = ''
  validationMessage.value = ''
  try {
    applyConfig(await profileApi.getQuestionnaire())
  } catch (error) {
    questionnaireConfig.value = null
    formData.value = {}
    loadError.value = error instanceof ApiRequestError && error.status === 401
      ? '登录状态已失效，请重新登录后再填写问卷。'
      : '请稍后重试，或检查学习画像服务是否可用。'
  } finally {
    loadingQuestionnaire.value = false
  }
}

function applyConfig(config: QuestionnaireConfig, defaults: QuestionnaireFormData = {}) {
  if (!config.questions.length) {
    questionnaireConfig.value = null
    currentStep.value = 0
    formData.value = {}
    return
  }
  questionnaireConfig.value = config
  currentStep.value = 0
  formData.value = Object.fromEntries(config.questions.map((question) => [
    question.key,
    defaults[question.key] ?? (question.type === 'multiple' ? [] : ''),
  ]))
}

function isQuestionComplete(question: QuestionnaireQuestion) {
  if (!question.required) return true
  const answer = formData.value[question.key]
  return Array.isArray(answer) ? answer.length > 0 : Boolean(answer?.trim())
}

function isSelected(question: QuestionnaireQuestion, option: string) {
  const answer = formData.value[question.key]
  return Array.isArray(answer) ? answer.includes(option) : answer === option
}

function setSingleAnswer(key: string, option: string) {
  formData.value[key] = option
  validationMessage.value = ''
}

function toggleMultipleAnswer(key: string, option: string) {
  const current = formData.value[key]
  const next = Array.isArray(current) ? [...current] : []
  const index = next.indexOf(option)
  if (index >= 0) next.splice(index, 1)
  else next.push(option)
  formData.value[key] = next
  validationMessage.value = ''
}

function textAnswer(key: string) {
  const answer = formData.value[key]
  return Array.isArray(answer) ? '' : answer ?? ''
}

function setTextAnswer(key: string, event: Event) {
  formData.value[key] = (event.target as HTMLInputElement).value
  validationMessage.value = ''
}

function nextStep() {
  if (!currentStepComplete.value) {
    validationMessage.value = '请完成本页必填项后再继续。'
    return
  }
  if (currentStep.value < stepCount.value - 1) currentStep.value += 1
  validationMessage.value = ''
  window.scrollTo({ top: 0, behavior: 'smooth' })
}

function previousStep() {
  if (currentStep.value > 0) currentStep.value -= 1
  validationMessage.value = ''
  window.scrollTo({ top: 0, behavior: 'smooth' })
}

function postponeQuestionnaire() {
  void router.replace(safeRedirectPath())
}

function safeRedirectPath() {
  const raw = Array.isArray(route.query.redirect) ? route.query.redirect[0] : route.query.redirect
  if (
    typeof raw === 'string'
    && raw.startsWith('/')
    && !raw.startsWith('/admin')
    && !['/login', '/register', '/questionnaire'].includes(raw)
  ) return raw
  return '/'
}

async function submitQuestionnaire() {
  if (!questionnaireConfig.value || !allRequiredComplete.value || submitting.value) return
  if (!userStore.ensureValidSession()) {
    await promptLoginRequired(router, route, { message: '提交学习问卷需要登录后才能使用。' })
    return
  }

  submitting.value = true
  try {
    await profileStore.submitQuestionnaireAndRefresh({
      questionnaire_version: questionnaireConfig.value.version,
      answers: formData.value,
    })
    ElMessage.success('学习画像已生成')
    await router.push('/profile')
  } catch (error) {
    if (!(error instanceof ApiRequestError && error.status === 401)) {
      ElMessage.error('问卷提交失败，请稍后重试')
    }
  } finally {
    submitting.value = false
  }
}
</script>

<style scoped lang="scss">
.questionnaire-page {
  min-height: calc(100vh - var(--ea-header-height));
  color: var(--ea-text-primary);
  background: #fff;
}

.questionnaire-page__inner {
  width: min(872px, calc(100% - 40px));
  margin: 0 auto;
  padding: 71px 0 108px;
}

.questionnaire-page__header {
  display: flex;
  align-items: center;
  text-align: center;
  flex-direction: column;
}

.questionnaire-page__step {
  display: inline-flex;
  min-width: 68px;
  height: 30px;
  padding: 0 15px;
  align-items: center;
  justify-content: center;
  color: var(--ea-primary);
  font-size: 16px;
  font-weight: 600;
  border-radius: 999px;
  background: var(--ea-primary-soft);
}

.questionnaire-page__header h1 {
  margin: 34px 0 0;
  color: #0b1222;
  font-size: 38px;
  font-weight: 700;
  line-height: 1.3;
  letter-spacing: 0.01em;
}

.questionnaire-page__header p {
  margin: 15px 0 0;
  color: var(--ea-text-secondary);
  font-size: 17px;
  line-height: 28px;
}

.questionnaire-page__questions {
  display: grid;
  gap: 44px;
  margin-top: 54px;
}

.questionnaire-question h2 {
  margin: 0 0 38px;
  color: #111827;
  font-size: 27px;
  font-weight: 600;
  line-height: 1.35;
  text-align: center;
}

.questionnaire-question h2 span {
  margin-left: 8px;
  color: var(--ea-text-tertiary);
  font-size: 13px;
  font-weight: 400;
}

.questionnaire-question__options {
  display: grid;
  gap: 18px;
}

.questionnaire-option {
  display: flex;
  min-height: 108px;
  padding: 0 34px;
  align-items: center;
  gap: 48px;
  color: #111827;
  font-size: 18px;
  border: 1px solid var(--ea-border-strong);
  border-radius: 10px;
  background: #fff;
  cursor: pointer;
  transition: border-color 0.16s ease, background-color 0.16s ease, box-shadow 0.16s ease;
}

.questionnaire-option:hover,
.questionnaire-option:focus-within {
  border-color: #8fb3ff;
}

.questionnaire-option--selected {
  border-color: var(--ea-primary);
  background: #f7faff;
  box-shadow: 0 0 0 1px rgba(7, 84, 254, 0.04);
}

.questionnaire-option input {
  width: 25px;
  height: 25px;
  margin: 0;
  flex: 0 0 25px;
  accent-color: var(--ea-primary);
  cursor: pointer;
}

.questionnaire-question__text {
  width: 100%;
  height: 64px;
  padding: 0 22px;
  color: #111827;
  font: inherit;
  font-size: 17px;
  border: 1px solid var(--ea-border-strong);
  border-radius: 10px;
  outline: none;
}

.questionnaire-question__text:focus {
  border-color: var(--ea-primary);
  box-shadow: 0 0 0 3px rgba(7, 84, 254, 0.1);
}

.questionnaire-page__validation {
  margin: 20px 0 0;
  color: var(--ea-danger);
  font-size: 14px;
  text-align: center;
}

.questionnaire-page__actions {
  position: relative;
  display: block;
  height: 52px;
  margin-top: 44px;
}

.questionnaire-page__actions button {
  display: inline-flex;
  height: 52px;
  align-items: center;
  justify-content: center;
  font-size: 17px;
  font-weight: 500;
  border-radius: 7px;
}

.questionnaire-page__skip,
.questionnaire-page__back {
  position: absolute;
  left: 109px;
  width: 150px;
  min-width: 150px;
  color: var(--ea-text-secondary);
  background: transparent;
}

.questionnaire-page__primary {
  position: absolute;
  left: 525px;
  width: 254px;
  color: #fff;
  background: var(--ea-primary);
}

.questionnaire-page__primary:hover:not(:disabled) {
  background: var(--ea-primary-hover);
}

.questionnaire-page__primary:disabled {
  cursor: not-allowed;
  opacity: 0.45;
}

.questionnaire-page__state {
  display: flex;
  min-height: 610px;
  align-items: center;
  justify-content: center;
  text-align: center;
  flex-direction: column;
}

.questionnaire-page__state h1 {
  margin: 22px 0 0;
  font-size: 30px;
}

.questionnaire-page__state p {
  margin: 14px 0 0;
  color: var(--ea-text-secondary);
}

.questionnaire-page__state button {
  height: 44px;
  margin-top: 24px;
  padding: 0 28px;
  color: #fff;
  border-radius: 7px;
  background: var(--ea-primary);
}

.questionnaire-page__state-spinner {
  width: 40px;
  height: 40px;
  color: var(--ea-primary);
  font-size: 40px;
  animation: questionnaire-spin 0.8s linear infinite;
}

@keyframes questionnaire-spin {
  to { transform: rotate(360deg); }
}

@media (max-width: 760px) {
  .questionnaire-page__inner {
    padding-top: 44px;
  }

  .questionnaire-page__header h1 {
    margin-top: 26px;
    font-size: 30px;
  }

  .questionnaire-page__header p {
    font-size: 15px;
  }

  .questionnaire-page__questions {
    margin-top: 40px;
  }

  .questionnaire-question h2 {
    margin-bottom: 24px;
    font-size: 22px;
  }

  .questionnaire-option {
    min-height: 82px;
    padding: 0 22px;
    gap: 24px;
    font-size: 16px;
  }

  .questionnaire-page__actions {
    display: grid;
    gap: 12px;
    grid-template-columns: 1fr 1fr;
  }

  .questionnaire-page__actions button,
  .questionnaire-page__primary {
    position: static;
    width: 100%;
    min-width: 0;
  }
}
</style>
