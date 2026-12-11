<template>
  <section
    class="generation-clarification-page"
    aria-labelledby="generation-clarification-title"
  >
    <div class="generation-clarification-page__inner">
      <header class="generation-clarification-page__intro">
        <h1 id="generation-clarification-title">
          再确认{{ questionCountText }}个细节
        </h1>
        <p>这些信息会直接影响课程深度和实践内容。</p>
      </header>

      <section class="generation-clarification-page__goal">
        <span>当前学习目标</span>
        <strong>{{ goal || '尚未填写学习目标' }}</strong>
      </section>

      <ol class="generation-clarification-page__questions">
        <li
          v-for="(question, questionIndex) in questions"
          :key="question"
        >
          <h2>{{ questionIndex + 1 }}. {{ question }}</h2>

          <div
            v-if="optionsForQuestion(question).length"
            class="generation-clarification-page__options"
            role="radiogroup"
            :aria-label="question"
          >
            <button
              v-for="option in optionsForQuestion(question)"
              :key="option"
              type="button"
              class="generation-clarification-page__option"
              :class="{ 'generation-clarification-page__option--selected': answers[question] === option }"
              data-testid="clarification-option"
              :data-selected="String(answers[question] === option)"
              role="radio"
              :aria-checked="answers[question] === option"
              @click="answers[question] = option"
            >
              <span
                class="generation-clarification-page__radio"
                aria-hidden="true"
              />
              <span>{{ option }}</span>
            </button>
          </div>

          <label
            v-else
            class="generation-clarification-page__freeform"
          >
            <span class="sr-only">{{ question }}</span>
            <input
              v-model="answers[question]"
              data-testid="clarification-text-input"
              type="text"
              maxlength="300"
              placeholder="请输入你的补充说明"
            >
          </label>
        </li>
      </ol>

      <p
        v-if="userAction && userAction.code !== 'provide_clarification'"
        class="generation-clarification-page__notice"
        role="alert"
      >
        {{ userAction.message }}
      </p>

      <footer class="generation-clarification-page__actions">
        <button
          type="button"
          class="generation-clarification-page__back"
          data-testid="clarification-back"
          :disabled="submitting"
          @click="emit('back')"
        >
          <el-icon aria-hidden="true">
            <ArrowLeft />
          </el-icon>
          返回修改目标
        </button>
        <button
          type="button"
          class="generation-clarification-page__submit"
          data-testid="clarification-submit"
          :disabled="!clarificationComplete || submitting"
          @click="submitAnswers"
        >
          {{ submitting ? '正在确认…' : '确认并继续' }}
        </button>
      </footer>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, reactive, watch } from 'vue'
import { ArrowLeft } from '@element-plus/icons-vue'
import type { GenerationUserAction } from '@/composables/useGenerationTask'

const props = withDefaults(defineProps<{
  goal: string
  questions: string[]
  submitting: boolean
  userAction?: GenerationUserAction | null
  visualFixture?: boolean
}>(), {
  userAction: null,
  visualFixture: false,
})

const emit = defineEmits<{
  clarify: [answers: Record<string, string>]
  back: []
}>()

const answers = reactive<Record<string, string>>({})

const questionCountText = computed(() => {
  const labels = ['零', '一', '两', '三', '四', '五', '六', '七', '八', '九', '十']
  return labels[props.questions.length] ?? String(props.questions.length)
})

const clarificationComplete = computed(() => props.questions.every(
  (question) => Boolean(answers[question]?.trim()),
))

watch(
  () => [props.questions, props.visualFixture] as const,
  () => {
    Object.keys(answers).forEach((question) => delete answers[question])
    props.questions.forEach((question, index) => {
      if (!props.visualFixture) return
      const options = optionsForQuestion(question)
      if (options.length) answers[question] = options[Math.min(index + 1, options.length - 1)]
    })
  },
  { immediate: true, deep: true },
)

function optionsForQuestion(question: string) {
  if (question.includes('重点偏向') || question.includes('哪个方向')) {
    return ['完整理解原理', '工程开发实践', '企业项目落地']
  }
  if (question.includes('多少实践') || question.includes('实践内容')) {
    return ['少量示例', '理论与实践均衡', '项目实践优先']
  }
  if (question.includes('概念理解') && question.includes('项目实操') && question.includes('考试准备')) {
    return ['概念理解', '项目实操', '考试准备']
  }
  if (question.includes('了解概念') && question.includes('完成练习') && question.includes('项目 Demo')) {
    return ['了解核心概念', '完成配套练习', '做出项目 Demo']
  }
  return []
}

function submitAnswers() {
  if (!clarificationComplete.value || props.submitting) return
  emit('clarify', Object.fromEntries(
    props.questions.map((question) => [question, answers[question].trim()]),
  ))
}
</script>

<style scoped lang="scss">
.generation-clarification-page {
  min-height: calc(100vh - var(--ea-header-height));
  color: var(--ea-text-primary);
  background: #fff;
}

.generation-clarification-page__inner {
  width: min(1036px, calc(100% - 40px));
  margin: 0 auto;
  padding: 56px 0 78px;
}

.generation-clarification-page__intro {
  text-align: center;
}

.generation-clarification-page__intro h1 {
  margin: 0;
  color: #0b1222;
  font-size: 43px;
  font-weight: 700;
  line-height: 1.25;
  letter-spacing: 0.01em;
}

.generation-clarification-page__intro p {
  margin-top: 17px;
  color: var(--ea-text-secondary);
  font-size: 18px;
  line-height: 28px;
}

.generation-clarification-page__goal {
  display: flex;
  min-height: 116px;
  margin-top: 30px;
  padding: 23px 20px;
  justify-content: center;
  flex-direction: column;
  border: 1px solid var(--ea-border);
  border-radius: 8px;
  background: #fbfcfe;
}

.generation-clarification-page__goal span {
  color: #475569;
  font-size: 16px;
  font-weight: 600;
}

.generation-clarification-page__goal strong {
  margin-top: 18px;
  color: #111827;
  font-size: 19px;
  font-weight: 500;
  line-height: 1.45;
}

.generation-clarification-page__questions {
  display: grid;
  gap: 64px;
  margin-top: 56px;
}

.generation-clarification-page__questions h2 {
  margin: 0 0 26px 4px;
  color: #111827;
  font-size: 20px;
  font-weight: 600;
  line-height: 1.4;
}

.generation-clarification-page__options {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 20px;
}

.generation-clarification-page__option {
  display: flex;
  height: 95px;
  padding: 0 26px;
  align-items: center;
  gap: 20px;
  color: #334155;
  font-size: 17px;
  text-align: left;
  border: 1px solid var(--ea-border-strong);
  border-radius: 8px;
  background: #fff;
  transition: border-color 0.16s ease, background-color 0.16s ease, box-shadow 0.16s ease;
}

.generation-clarification-page__option:hover,
.generation-clarification-page__option:focus-visible {
  border-color: #8fb3ff;
}

.generation-clarification-page__option--selected {
  border-color: var(--ea-primary);
  background: #f7faff;
  box-shadow: 0 0 0 1px rgba(7, 84, 254, 0.05);
}

.generation-clarification-page__radio {
  position: relative;
  width: 20px;
  height: 20px;
  flex: 0 0 20px;
  border: 2px solid #c3cedd;
  border-radius: 50%;
  background: #fff;
}

.generation-clarification-page__option--selected .generation-clarification-page__radio {
  border: 6px solid var(--ea-primary);
}

.generation-clarification-page__freeform input {
  width: 100%;
  height: 58px;
  padding: 0 20px;
  color: var(--ea-text-primary);
  font: inherit;
  font-size: 16px;
  border: 1px solid var(--ea-border-strong);
  border-radius: 8px;
  outline: none;
}

.generation-clarification-page__freeform input:focus {
  border-color: var(--ea-primary);
  box-shadow: 0 0 0 3px rgba(7, 84, 254, 0.1);
}

.generation-clarification-page__notice {
  margin: 20px 0 0;
  color: var(--ea-danger);
  font-size: 13px;
  text-align: right;
}

.generation-clarification-page__actions {
  display: flex;
  margin-top: 43px;
  padding-top: 26px;
  align-items: center;
  justify-content: space-between;
  border-top: 1px solid var(--ea-border-light);
}

.generation-clarification-page__back,
.generation-clarification-page__submit {
  display: inline-flex;
  height: 54px;
  padding: 0 28px;
  align-items: center;
  justify-content: center;
  gap: 10px;
  font-size: 16px;
  font-weight: 500;
  border-radius: 6px;
}

.generation-clarification-page__back {
  min-width: 194px;
  color: #64748b;
  border: 1px solid var(--ea-border-strong);
  background: #fff;
}

.generation-clarification-page__submit {
  min-width: 175px;
  color: #fff;
  background: var(--ea-primary);
}

.generation-clarification-page__submit:hover:not(:disabled) {
  background: var(--ea-primary-hover);
}

.generation-clarification-page__back:disabled,
.generation-clarification-page__submit:disabled {
  cursor: not-allowed;
  opacity: 0.5;
}

.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
}

@media (max-width: 820px) {
  .generation-clarification-page__inner {
    width: calc(100% - 32px);
    padding-top: 34px;
  }

  .generation-clarification-page__intro h1 {
    font-size: 31px;
  }

  .generation-clarification-page__goal {
    margin-top: 24px;
  }

  .generation-clarification-page__questions {
    gap: 42px;
    margin-top: 40px;
  }

  .generation-clarification-page__options {
    grid-template-columns: 1fr;
    gap: 12px;
  }

  .generation-clarification-page__option {
    height: 72px;
  }
}

@media (max-width: 520px) {
  .generation-clarification-page__goal {
    padding: 20px 16px;
  }

  .generation-clarification-page__actions {
    align-items: stretch;
    flex-direction: column-reverse;
    gap: 12px;
  }
}
</style>
